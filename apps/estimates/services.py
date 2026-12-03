"""Commercial Estimate PDF rendering and immutable private snapshots."""
import base64
from io import BytesIO

from django.db import transaction
from django.template.loader import render_to_string
from django.core.files.base import ContentFile
from apps.settings_app.models import CompanyProfile, PaymentConfiguration, StateProfile
from apps.documents.models import EstimateDocument
from .models import Estimate


def _image_data_uri(file_field, max_side=1550):
    """Read approved private images through their storage and embed resized data URIs.

    No public URL or filesystem path is exposed to WeasyPrint.
    """
    if not file_field:
        return None
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with file_field.open('rb') as source:
            with Image.open(source) as raw:
                image = ImageOps.exif_transpose(raw)
                image.thumbnail((max_side, max_side))
                if image.mode not in ('RGB', 'L'):
                    image = image.convert('RGB')
                output = BytesIO()
                image.save(output, format='JPEG', quality=80, optimize=True)
    except (OSError, ValueError, UnidentifiedImageError):
        return None
    return 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')


def build_pdf(estimate):
    from weasyprint import HTML
    estimate = Estimate.objects.select_related('client','property').get(pk=estimate.pk)
    company = CompanyProfile.objects.first()
    payment = PaymentConfiguration.objects.first()
    state_profile = StateProfile.objects.filter(state=estimate.property.state).first()
    logo = _image_data_uri(company.logo, 620) if company and company.logo else None
    photos = []
    for doc in estimate.documents.filter(kind='photo').order_by('created_at', 'pk'):
        image = _image_data_uri(doc.file)
        if image:
            photos.append({'image': image})
        else:
            import logging
            logging.getLogger(__name__).warning('Estimate photo %s could not be embedded in PDF', doc.pk)
    html = render_to_string('pdf/estimate.html', {
        'estimate': estimate,
        'company': company,
        'card': payment,
        'state_profile': state_profile,
        'logo_image': logo,
        'items': estimate.lines.filter(kind='item'),
        'materials': estimate.lines.filter(kind='material'),
        'photos': photos,
    })
    return HTML(string=html, base_url=None).write_pdf()


def snapshot_pdf(estimate, user):
    with transaction.atomic():
        locked = Estimate.objects.select_for_update().get(pk=estimate.pk)
        latest = EstimateDocument.objects.filter(estimate=locked, kind='pdf').order_by('-version').first()
        version = (latest.version if latest else 0) + 1
        content = build_pdf(locked)
        doc = EstimateDocument(estimate=locked, kind='pdf', original_name=f'{locked.number}-v{version}.pdf', version=version, uploaded_by=user)
        doc.file.save(doc.original_name, ContentFile(content), save=False)
        try:
            doc.save()
        except Exception:
            doc.file.delete(save=False)
            raise
        return doc
