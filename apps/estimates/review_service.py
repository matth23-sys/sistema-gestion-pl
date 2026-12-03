"""Public estimate review token and company notification logic."""
import hashlib
import secrets
from datetime import datetime, time, timedelta
from django.core.mail import EmailMultiAlternatives, get_connection
from django.utils import timezone
from django.utils.html import escape
from apps.settings_app.models import CompanyProfile, SMTPConfiguration
from apps.settings_app.secrets import decrypt_secret
from email.utils import formataddr
from .models import EstimateReviewLink


def token_digest(raw):
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def create_review_link(estimate, pdf, recipient):
    token = secrets.token_urlsafe(36)
    end_of_day = timezone.make_aware(datetime.combine(estimate.valid_until, time.max))
    return EstimateReviewLink.objects.create(
        estimate=estimate, pdf_document=pdf, recipient_email=recipient,
        token_digest=token_digest(token), expires_at=end_of_day, is_active=False
    ), token


def customer_link(token):
    from django.shortcuts import get_object_or_404
    link = get_object_or_404(EstimateReviewLink.objects.select_related('estimate', 'pdf_document', 'estimate__client'), token_digest=token_digest(token))
    return link


def smtp_connection():
    smtp = SMTPConfiguration.objects.first()
    if not smtp or not smtp.is_enabled or not smtp.host or not smtp.from_email:
        raise RuntimeError('Company SMTP is not configured.')
    connection = get_connection(
        backend='django.core.mail.backends.smtp.EmailBackend',
        host=smtp.host, port=smtp.port, username=smtp.username,
        password=decrypt_secret(smtp.encrypted_password),
        use_tls=smtp.use_tls, use_ssl=smtp.use_ssl, timeout=20
    )
    sender = formataddr((smtp.from_name, smtp.from_email)) if smtp.from_name else smtp.from_email
    return connection, sender


def notify_company(link):
    company = CompanyProfile.objects.first()
    smtp = SMTPConfiguration.objects.first()
    destination = (company.email if company else '') or (smtp.from_email if smtp else '')
    if not destination:
        raise RuntimeError('Company notification address is not configured.')
    connection, sender = smtp_connection()
    name = link.estimate.client.display_name
    choice = 'APPROVED' if link.decision == 'approved' else 'REQUESTED CHANGES'
    subject = f'{link.estimate.number} - Customer {choice}'
    details = link.change_request if link.decision == 'changes' else 'The customer accepted this estimate.'
    safe_details = escape(details).replace('\n', '<br>')
    html = (f'<div style="font-family:Arial,sans-serif;max-width:620px;margin:auto;border:1px solid #dce3eb">'
        f'<div style="background:#102137;color:#fff;padding:24px;border-bottom:4px solid #b89352"><h2>Pro Legacy Corp</h2><p>Estimate response received</p></div>'
        f'<div style="padding:25px;color:#14283f"><h3>{escape(choice)}</h3><p>Estimate: <b>{escape(link.estimate.number)}</b></p>'
        f'<p>Customer: {escape(name)}</p><p>{safe_details}</p>'
        f'<p>Open your CRM to review the estimate and its activity.</p></div></div>')
    message = EmailMultiAlternatives(subject, f'Estimate: {link.estimate.number}\nCustomer: {name}\n{details}', sender, [destination], connection=connection)
    message.attach_alternative(html, 'text/html')
    if message.send(fail_silently=False) != 1:
        raise RuntimeError('SMTP did not accept the company notification.')
