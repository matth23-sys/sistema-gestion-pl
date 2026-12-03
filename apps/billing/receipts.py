"""One receipt renderer for authorized downloads and confirmed payment emails."""
from django.template.loader import render_to_string
from apps.settings_app.models import CompanyProfile
from apps.contracts.services import _image_data_uri

def receipt_pdf(payment):
    from weasyprint import HTML
    if payment.status != 'confirmed':
        raise ValueError('Only confirmed payments have receipts.')
    company = CompanyProfile.objects.order_by('pk').first()
    logo = _image_data_uri(company.logo, 500) if company and company.logo else ''
    html = render_to_string('billing/receipt.html', {'payment': payment, 'account': payment.account,
        'refunds': payment.refunds.filter(status='succeeded'), 'logo': logo})
    return HTML(string=html).write_pdf()
