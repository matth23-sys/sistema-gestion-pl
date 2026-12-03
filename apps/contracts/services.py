from email.mime.image import MIMEImage
from email.utils import formataddr
import logging
logger=logging.getLogger(__name__)
"""Contract snapshots, PDFs, SMTP notifications and secure customer links."""
import base64
import hashlib
import ipaddress
import json
import secrets
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from urllib.parse import urlparse
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from apps.settings_app.models import CompanyProfile, StateProfile, SMTPConfiguration
from apps.settings_app.secrets import decrypt_secret
from .pricing import price_breakdown, has_test_card_surcharge, TEST_CARD_NOTICE
from .state_terms import STATE_TERMS, DEFAULT_INSTRUCTIONS, DEFAULT_PAYMENT, DEFAULT_FINANCING, CARD_NOTICE, DEFAULT_WORKMANSHIP, DEFAULT_MANUFACTURER_WARRANTY, DEFAULT_REPAIR_WARRANTY
from .models import Contract, ContractVersion, ContractReviewLink, ContractNotification
from .master_terms import MASTER_CLAUSES, STATE_NAMES

CONSENT = ('I have reviewed the entire contract and agree to its terms. '
           'By signing electronically, I intend to sign this agreement and consent to electronic records.')

def _image_data_uri(field_file, max_px=900):
    """Embed PRIVATE images as stable data URIs inside the immutable PDF snapshot."""
    if not field_file:
        return ''
    try:
        from PIL import Image, ImageOps
        with field_file.open('rb') as fh:
            raw=fh.read(12*1024*1024+1)
        if len(raw)>12*1024*1024:return ''
        with Image.open(BytesIO(raw)) as im:
            im=ImageOps.exif_transpose(im)
            im.thumbnail((max_px,max_px))
            if im.mode not in ('RGB','L'):im=im.convert('RGB')
            buffer=BytesIO();im.save(buffer,format='PNG',optimize=True)
        return 'data:image/png;base64,'+base64.b64encode(buffer.getvalue()).decode('ascii')
    except Exception:
        logger.exception('Unable to embed PDF image')
        return ''

def token_hash(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()

def amount(value):
    return str(value.quantize(Decimal('0.01')))

def build_snapshot(contract):
    company = CompanyProfile.objects.first()
    license = StateProfile.objects.filter(state=contract.property.state).first()
    prop=contract.property
    sandbox_fee = has_test_card_surcharge(contract)
    breakdown=price_breakdown(contract.subtotal,contract.discount_amount,contract.tax_amount,contract.total_override,contract.payment_method,contract.property.state,test_surcharge=sandbox_fee)
    base=max(Decimal('0'), contract.subtotal-contract.discount_amount)
    discount_pct=(contract.discount_amount*100/contract.subtotal) if contract.subtotal else Decimal('0')
    tax_pct=(contract.tax_amount*100/base) if base else Decimal('0')
    return {
        'template_revision':'contract_v9_1',
        'number':contract.number, 'title':contract.title, 'date':str(contract.issued_on or timezone.localdate()), 'expires_on':str(contract.expires_on or ''),
        'state_name':STATE_NAMES.get(prop.state,prop.state), 'source_invoice':contract.source_invoice.number if contract.source_invoice_id else '',
        'customer':contract.client.display_name, 'customer_email':contract.client.email,
        'customer_phone':contract.client.phone, 'customer_work_phone':'',
        'property_address':', '.join(x for x in [prop.address, prop.address_2, prop.city, prop.state, prop.zip_code] if x),
        'property_street':', '.join(x for x in [prop.address, prop.address_2] if x),
        'property_city':prop.city, 'property_zip':prop.zip_code,
        'state':prop.state,'state_license':license.license_number if license else '',
        'license_expiration':str(license.license_expiration or '') if license else '',
        'company':company.name if company else 'Pro Legacy Corp',
        'company_email':company.email if company else '',
        'company_phone':company.phone if company else '', 'company_website':company.website if company else '',
        'company_address':', '.join(str(x) for x in [company.address,company.city,company.state,company.zip_code] if x) if company else '',
        'signer_name':company.signer_name if company else '', 'signer_title':company.signer_title if company else '',
        'salesperson_name':contract.salesperson_name,
        'logo_image':_image_data_uri(company.logo,500) if company and company.logo else '',
        'company_signature_image':_image_data_uri(company.signature,500) if company and company.signature else '',
        'scope':contract.scope,'exclusions':contract.exclusions,'additional_work':contract.additional_work,
        'service_category':contract.service_category,'work_included':contract.work_included,
        'special_instructions':contract.special_instructions or DEFAULT_INSTRUCTIONS, 'start_date':str(contract.start_date or ''),
        'completion_date':str(contract.completion_date or ''), 'manufacturer':contract.manufacturer,
        'product_specifications':contract.product_specifications, 'workmanship_warranty':contract.workmanship_warranty or DEFAULT_WORKMANSHIP,
        'repair_warranty':contract.repair_warranty or DEFAULT_REPAIR_WARRANTY,'manufacturer_warranty':contract.manufacturer_warranty or DEFAULT_MANUFACTURER_WARRANTY,
        'state_addendum': ('\n\n'.join(x for x in [STATE_TERMS.get(prop.state,''), (contract.state_addendum or '').strip()] if x)).strip(),'deposit_amount':amount(contract.deposit_amount),
        'deposit_due':contract.deposit_due, 'final_payment_due':contract.final_payment_due,
        'legal_clauses':[{'number':n,'title':title,'body':body} for n,title,body in MASTER_CLAUSES if n not in (21,)],
        'photos':[{'image':image,'name':photo.original_name} for photo in contract.photos.select_related('source_document').all() for image in [_image_data_uri(photo.file if photo.file else photo.source_document.file if photo.source_document_id else None,900)] if image],
        'payment_terms':contract.payment_terms or DEFAULT_PAYMENT,'financing_terms':(contract.financing_terms or DEFAULT_FINANCING) if contract.payment_method=='financed' else '',
        'general_terms':contract.general_terms,'payment_method':contract.get_payment_method_display(),
        'test_card_surcharge':sandbox_fee,
        'card_fee_notice':('No surcharge is added to card payments in Connecticut.' if prop.state=='CT' else TEST_CARD_NOTICE if sandbox_fee else CARD_NOTICE) if contract.payment_method=='card' else '',
        'price_adjustment':amount(breakdown['base']-max(Decimal('0.00'),breakdown['original'])),
        'has_price_adjustment':contract.total_override is not None and breakdown['base'] != max(Decimal('0.00'),breakdown['original']),
        'calculated_project_price':amount(max(Decimal('0.00'),breakdown['original'])), 'card_fee_amount':amount(breakdown['card_fee']), 'project_amount_before_card_fee':amount(breakdown['base']), 'remaining_balance':amount(max(Decimal('0.00'),contract.total-contract.deposit_amount)), 'subtotal':amount(contract.subtotal),'discount_amount':amount(contract.discount_amount),'discount_percent':str(discount_pct.quantize(Decimal('0.001'))),'tax_amount':amount(contract.tax_amount),'tax_percent':str(tax_pct.quantize(Decimal('0.001'))),'total':amount(contract.total),
        'items':[{'kind':line.get_kind_display(),'description':line.description,'notes':line.notes,
                  'quantity':amount(line.quantity),'unit':line.unit,'unit_price':amount(line.unit_price),'amount':amount(line.amount)}
                 for line in contract.lines.all().order_by('kind','sort_order','pk')],
    }

def make_pdf(snapshot, *, signature=None):
    from weasyprint import HTML
    # A customer may sign an already-sent V5 contract after this patch is deployed.
    # Keep that version's layout; never silently substitute a new legal document.
    template = ({'contract_v9_1':'pdf/contract_v9_1.html', 'contract_v9':'pdf/contract_v9.html', 'contract_v6':'pdf/contract.html'}.get(snapshot.get('template_revision'), 'pdf/contract_legacy_v5.html'))
    return HTML(string=render_to_string(template, {
        's':snapshot, 'logo':snapshot.get('logo_image', ''),
        'company_signature':snapshot.get('company_signature_image', ''),
        'signed':signature,
    })).write_pdf()

def create_version(contract):
    """Called within a locked contract transaction, only while editable."""
    last=contract.versions.order_by('-number').first()
    number=last.number+1 if last else 1
    snapshot=build_snapshot(contract)
    pdf=make_pdf(snapshot)
    ver=ContractVersion(contract=contract,number=number,snapshot=snapshot,pdf_sha256=hashlib.sha256(pdf).hexdigest())
    ver.pdf.save(f'{contract.number}-v{number}.pdf',ContentFile(pdf),save=False)
    try:ver.save()
    except Exception:
        ver.pdf.delete(save=False)
        raise
    return ver

def public_origin(request):
    import os
    origin=os.environ.get('PLG_PUBLIC_BASE_URL','').strip().rstrip('/')
    if origin:
        parsed=urlparse(origin)
        if parsed.scheme not in ('http','https') or not parsed.netloc or parsed.path or parsed.username or parsed.password:
            raise ValueError('PLG_PUBLIC_BASE_URL must be an origin (https://crm.example.com).')
        if not settings.DEBUG and parsed.scheme!='https':
            raise ValueError('Public contract signing requires HTTPS.')
        return origin
    if not settings.DEBUG and not request.is_secure():
        raise ValueError('Set PLG_PUBLIC_BASE_URL to HTTPS before public contract delivery.')
    return request.build_absolute_uri('/').rstrip('/')

def smtp_sender():
    smtp=SMTPConfiguration.objects.first()
    if not smtp or not smtp.is_enabled or not smtp.host or not smtp.from_email:
        raise RuntimeError('SMTP is not configured or enabled.')
    conn=get_connection(backend='django.core.mail.backends.smtp.EmailBackend',host=smtp.host,port=smtp.port,
        username=smtp.username,password=decrypt_secret(smtp.encrypted_password),use_tls=smtp.use_tls,use_ssl=smtp.use_ssl,timeout=20)
    return conn,formataddr(('Pro Legacy Corp',smtp.from_email))

def send_notice(contract, recipient, subject, text_body, html_body, *, event, attachment=None):
    notice=ContractNotification.objects.create(contract=contract,event=event,recipient=recipient,subject=subject)
    try:
        conn,sender=smtp_sender()
        msg=EmailMultiAlternatives(subject,text_body,sender,[recipient],connection=conn)
        msg.attach_alternative(html_body,'text/html')
        if event in ('contract_sent','signed_copy') and 'cid:plg-contract-logo' in html_body:
            company=CompanyProfile.objects.first()
            if company and company.logo:
                try:
                    with company.logo.open('rb') as image_file:
                        image_data=image_file.read(2*1024*1024+1)
                    if image_data and len(image_data)<=2*1024*1024:
                        from PIL import Image as PILImage
                        from io import BytesIO
                        with PILImage.open(BytesIO(image_data)) as img:
                            img.thumbnail((240,160))
                            converted=BytesIO();img.convert('RGB').save(converted,format='JPEG',quality=85)
                        inline_image=MIMEImage(converted.getvalue(),_subtype='jpeg')
                        inline_image.add_header('Content-ID','<plg-contract-logo>')
                        inline_image.add_header('Content-Disposition','inline',filename='logo.jpg')
                        msg.attach(inline_image)
                except Exception:
                    logger.exception('Unable to embed company logo in contract email')
        if attachment:
            name,data=attachment
            msg.attach(name,data,'application/pdf')
        if msg.send(fail_silently=False)!=1:raise RuntimeError('SMTP did not confirm delivery')
    except Exception as exc:
        notice.error=str(exc)[:2000];notice.save(update_fields=['error'])
        raise
    notice.sent=True;notice.save(update_fields=['sent'])

def notify_company(link):
    contract=link.contract_version.contract
    company=CompanyProfile.objects.first()
    smtp=SMTPConfiguration.objects.first()
    recipient=(company.email if company else '') or (smtp.from_email if smtp else '')
    if not recipient:raise RuntimeError('No company notification address')
    decision='SIGNED' if link.decision=='signed' else 'REQUESTED CHANGES'
    subject=f'{contract.number}: Customer {decision}'
    note=link.change_request if link.decision=='changes' else 'The customer signed the contract.'
    from django.utils.html import escape
    body=render_to_string('emails/contract_notice.html',{'company':'Pro Legacy Corp','title':subject,'body':note,
        'contract':contract,'safe_note':escape(note)})
    send_notice(contract,recipient,subject,note,body,event=link.decision)

def extract_ip(request):
    # Never trust forwarded headers unless a trusted reverse proxy parses them.
    value=request.META.get('REMOTE_ADDR','')
    try:return str(ipaddress.ip_address(value))
    except ValueError:return None

def normalize_signature(value):
    """Allow a small raster PNG drawn by the browser; never accept arbitrary URLs/SVG."""
    if not value:return ''
    if not value.startswith('data:image/png;base64,'):
        raise ValueError('Only PNG signatures are permitted.')
    data=base64.b64decode(value.split(',',1)[1],validate=True)
    if len(data)>150_000:raise ValueError('Signature image is too large')
    from PIL import Image
    with Image.open(BytesIO(data)) as image:
        if image.format!='PNG' or image.width>1000 or image.height>400 or image.width<60 or image.height<15:
            raise ValueError('Invalid signature dimensions')
        image.verify()
    return value

def sign_version(version, *, signer_name, signer_email, signature_image, request):
    """Signing is irreversible; caller must hold row locks."""
    if version.accepted_at or version.signed_pdf:
        raise ValueError('This version has already been signed.')
    when=timezone.now()
    evidence={'name':signer_name,'email':signer_email,'date':when.isoformat(),'ip':extract_ip(request),
              'user_agent':request.META.get('HTTP_USER_AGENT','')[:500], 'consent':CONSENT,
              'signed_image':signature_image}
    rendered=make_pdf(version.snapshot,signature=evidence)
    version.signed_pdf_sha256=hashlib.sha256(rendered).hexdigest()
    version.signed_pdf.save(f'{version.contract.number}-signed-v{version.number}.pdf',ContentFile(rendered),save=False)
    version.signer_name=signer_name
    version.signer_email=signer_email
    version.signature_image=signature_image
    version.accepted_ip=evidence['ip']
    version.accepted_user_agent=evidence['user_agent']
    version.accepted_at=when
    version.consent_text=CONSENT
    try:version.save(update_fields=['signed_pdf','signed_pdf_sha256','signer_name','signer_email','signature_image','accepted_ip','accepted_user_agent','accepted_at','consent_text'])
    except Exception:
        version.signed_pdf.delete(save=False)
        raise
