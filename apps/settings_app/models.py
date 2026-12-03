from decimal import Decimal
from django.db import models
from .storage import PrivateFileStorage


class CompanyProfile(models.Model):
    name = models.CharField(max_length=180, default='Pro Legacy Corp')
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    website = models.CharField(max_length=253, blank=True, help_text="Domain or website address, for example roofingprolegacycorp.com")
    address = models.CharField(max_length=250, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=2, blank=True)
    zip_code = models.CharField(max_length=15, blank=True)
    logo = models.ImageField(upload_to='company/logos/', storage=PrivateFileStorage(), blank=True)
    signer_name = models.CharField(max_length=140, default='Luis Guaraca')
    signer_title = models.CharField(max_length=130, blank=True)
    signature = models.ImageField(upload_to='company/signatures/', storage=PrivateFileStorage(), blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class StateProfile(models.Model):
    STATES = [('NY', 'New York'), ('NJ', 'New Jersey'), ('CT', 'Connecticut')]
    state = models.CharField(max_length=2, unique=True, choices=STATES)
    license_number = models.CharField(max_length=150, blank=True)
    license_expiration = models.DateField(null=True, blank=True)
    license_document = models.FileField(upload_to='company/licenses/', storage=PrivateFileStorage(), blank=True)
    notes = models.TextField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    contact_email = models.EmailField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.get_state_display()


class PaymentConfiguration(models.Model):
    stripe_mode = models.CharField(max_length=4, choices=[('test', 'Test'), ('live', 'Live')], default='test')
    surcharge_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('2.90'))
    surcharge_enabled = models.BooleanField(default=False)
    surcharge_policy = models.TextField(blank=True, help_text='Compliance approval record; does not enable charging.')

    # =========================================================
    # Campos de Stripe restaurados (ya existen en la migración
    # 0002_provider_credentials).
    # Stripe sigue en modo test y el procesamiento de pagos
    # permanece deshabilitado.
    # =========================================================

    stripe_enabled = models.BooleanField(default=False)
    publishable_key = models.CharField(max_length=255, blank=True)
    encrypted_api_key = models.TextField(blank=True, editable=False)
    encrypted_webhook_secret = models.TextField(blank=True, editable=False)

    updated_at = models.DateTimeField(auto_now=True)


class SMTPConfiguration(models.Model):
    host = models.CharField(max_length=255, blank=True)
    port = models.PositiveIntegerField(default=587)
    use_tls = models.BooleanField(default=True)
    from_email = models.EmailField(blank=True)

    # =========================================================
    # Campos SMTP restaurados.
    # La contraseña se guarda cifrada, nunca en texto plano.
    # =========================================================

    username = models.CharField(max_length=255, blank=True)
    use_ssl = models.BooleanField(default=False)
    from_name = models.CharField(max_length=160, blank=True)
    reply_to = models.EmailField(blank=True)
    is_enabled = models.BooleanField(default=False)
    encrypted_password = models.TextField(blank=True, editable=False)

    updated_at = models.DateTimeField(auto_now=True)