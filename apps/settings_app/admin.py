from django.contrib import admin
from .models import CompanyProfile, StateProfile, PaymentConfiguration, SMTPConfiguration

admin.site.register(CompanyProfile)
admin.site.register(StateProfile)
admin.site.register(PaymentConfiguration)
admin.site.register(SMTPConfiguration)
