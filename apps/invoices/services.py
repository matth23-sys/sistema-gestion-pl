"""Invoice PDF preview and immutable delivery snapshots (private storage)."""
import hashlib
from django.core.files.base import ContentFile
from django.db import transaction
from django.template.loader import render_to_string
from apps.settings_app.models import CompanyProfile, StateProfile
from apps.estimates.services import _image_data_uri
from apps.documents.models import EstimateDocument
from .models import Invoice, InvoiceDocument


def build_pdf(invoice):
    from weasyprint import HTML
    invoice = Invoice.objects.select_related('client', 'property', 'source_estimate').get(pk=invoice.pk)
    company = CompanyProfile.objects.first()
    license_state = StateProfile.objects.filter(state=invoice.property.state).first()
    lines = list(invoice.lines.all())
    # Historical invoices created before the line-copy feature remain readable.
    if not lines and invoice.source_estimate_id:
        lines = list(invoice.source_estimate.lines.all())
    photos = []
    if invoice.source_estimate_id:
        photo_fields = [p.file for p in EstimateDocument.objects.filter(estimate_id=invoice.source_estimate_id, kind='photo').order_by('pk')[:12]]
    else:
        photo_fields = [p.file for p in invoice.photos.all().order_by('pk')[:12]]
    for field in photo_fields:
        content = _image_data_uri(field)
        if content:
            photos.append({'image':content})
    subtotal = sum((row.amount if hasattr(row, 'amount') else row.total for row in lines), __import__('decimal').Decimal('0.00'))
    html = render_to_string('pdf/invoice.html', {
        'invoice': invoice, 'company': company, 'state_profile': license_state,
        'logo_image': _image_data_uri(company.logo, 620) if company and company.logo else None,
        'lines': lines, 'items': [line for line in lines if line.kind == 'item'],
        'materials': [line for line in lines if line.kind == 'material'],
        'photos': photos, 'subtotal': subtotal,
        'card_fee': invoice.card_fee,
    })
    return HTML(string=html, base_url=None).write_pdf()


def snapshot_pdf(invoice):
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
        latest = InvoiceDocument.objects.filter(invoice=invoice).order_by('-version').first()
        version = latest.version + 1 if latest else 1
        content = build_pdf(invoice)
        document = InvoiceDocument(invoice=invoice, version=version, sha256=hashlib.sha256(content).hexdigest())
        document.file.save(f'{invoice.number}-v{version}.pdf', ContentFile(content), save=False)
        try:
            document.save()
        except Exception:
            document.file.delete(save=False)
            raise
        return document
