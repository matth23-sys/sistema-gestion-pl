from django.db import models
from django.conf import settings


class Client(models.Model):
    CUSTOMER_TYPES = [('residential', 'Residential'), ('commercial', 'Commercial')]
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    customer_type = models.CharField(max_length=15, choices=CUSTOMER_TYPES, default='residential')
    company_name = models.CharField(max_length=180, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    preferred_contact = models.CharField(max_length=15, choices=[('email', 'Email'), ('phone', 'Phone'), ('sms', 'SMS')], default='email')
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_clients')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def display_name(self):
        return self.company_name if self.customer_type == 'commercial' and self.company_name else f'{self.first_name} {self.last_name}'.strip()

    def __str__(self):
        return self.display_name


class Property(models.Model):
    STATES = [('NY', 'New York'), ('NJ', 'New Jersey'), ('CT', 'Connecticut')]
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name='properties')
    label = models.CharField(max_length=120, blank=True)
    address = models.CharField(max_length=250)
    address_2 = models.CharField(max_length=150, blank=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2, choices=STATES)
    zip_code = models.CharField(max_length=15)
    notes = models.TextField(blank=True)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.address}, {self.city}, {self.state} {self.zip_code}'
