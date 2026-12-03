"""Read only the configured company logo for branded templates."""
from django import template
from apps.settings_app.models import CompanyProfile
from apps.contracts.services import _image_data_uri

register = template.Library()


@register.simple_tag
def company_logo_data():
    company = CompanyProfile.objects.order_by('pk').first()
    return _image_data_uri(company.logo, 500) if company and company.logo else ''
