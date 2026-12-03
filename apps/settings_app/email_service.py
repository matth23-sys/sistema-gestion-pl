"""Shared company SMTP transport: plaintext by default; optional HTML and CID logo.

Existing callers keep the same API and mail format. Billing explicitly opts into
multipart/alternative HTML, and attaches the company's logo inline if available.
"""
import logging
from email.mime.image import MIMEImage
from email.utils import formataddr
from io import BytesIO

from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMessage, EmailMultiAlternatives, get_connection
from django.core.mail.message import SafeMIMEMultipart

from .models import CompanyProfile, SMTPConfiguration
from .secrets import decrypt_secret

logger = logging.getLogger(__name__)


class CompanyEmail(EmailMultiAlternatives):
    """HTML + inline image nested in multipart/related, files in multipart/mixed."""
    inline_logo = None

    def _create_message(self, msg):
        body = self._create_alternatives(msg)
        if self.inline_logo is not None:
            related = SafeMIMEMultipart(_subtype="related", encoding=self.encoding or "utf-8")
            related.attach(body)
            related.attach(self.inline_logo)
            body = related
        return self._create_attachments(body)


def _attach_company_logo(message, content_id):
    """Attach a small safe raster image with a stable Content-ID; never a public file URL."""
    if not content_id or not content_id.replace('-', '').replace('@', '').replace('.', '').isalnum():
        return False
    company = CompanyProfile.objects.order_by('pk').first()
    if not company or not company.logo:
        return False
    try:
        with company.logo.open('rb') as handle:
            raw = handle.read(2 * 1024 * 1024 + 1)
        if not raw or len(raw) > 2 * 1024 * 1024:
            return False
        from PIL import Image
        with Image.open(BytesIO(raw)) as image:
            image.thumbnail((240, 160))
            converted = BytesIO()
            image.convert('RGB').save(converted, format='JPEG', quality=85)
        part = MIMEImage(converted.getvalue(), _subtype='jpeg')
        part.add_header('Content-ID', f'<{content_id}>')
        part.add_header('Content-Disposition', 'inline', filename='pro-legacy-logo.jpg')
        message.inline_logo = part
        return True
    except Exception:
        logger.exception('Company logo could not be embedded in the payment request email.')
        return False


def send_company_email(subject, body, recipients, *, reply_to=None, html_body=None, inline_logo_cid=None, attachments=()):
    config = SMTPConfiguration.objects.order_by('pk').first()
    if not config or not config.is_enabled:
        raise ImproperlyConfigured('Company SMTP is not enabled.')
    if not config.host or not config.from_email:
        raise ImproperlyConfigured('SMTP host and sender are required.')
    password = decrypt_secret(config.encrypted_password)
    connection = get_connection(
        backend='django.core.mail.backends.smtp.EmailBackend',
        host=config.host, port=config.port, username=config.username,
        password=password, use_tls=config.use_tls, use_ssl=config.use_ssl,
        timeout=15,
    )
    sender = formataddr((config.from_name, config.from_email)) if config.from_name else config.from_email
    kwargs = {'reply_to': reply_to or ([config.reply_to] if config.reply_to else None), 'connection': connection}
    if html_body is None:
        message = EmailMessage(subject, body, sender, recipients, **kwargs)
    else:
        message = CompanyEmail(subject, body, sender, recipients, **kwargs)
        message.attach_alternative(html_body, 'text/html')
        if inline_logo_cid:
            _attach_company_logo(message, inline_logo_cid)
    for name, content, mimetype in attachments:
        message.attach(name, content, mimetype)
    return message.send(fail_silently=False)
