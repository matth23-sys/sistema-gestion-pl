"""Forms for company, provider configuration and private assets.

Provider credentials are encrypted on save and never rendered back to a browser.
Do not store plaintext passwords or Stripe secret keys in model fields.
"""

from django import forms
from .models import CompanyProfile, StateProfile, PaymentConfiguration, SMTPConfiguration
from .secrets import encrypt_secret


def validate_private_upload(upload, allowed_types, max_size=10 * 1024 * 1024):
    if not upload:
        return upload
    if upload.size > max_size:
        raise forms.ValidationError('File exceeds the 10 MB upload limit.')
    suffix = upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
    if suffix not in allowed_types:
        raise forms.ValidationError('Unsupported file type.')
    return upload


class CompanyProfileForm(forms.ModelForm):
    class Meta:
        model = CompanyProfile
        exclude = ('updated_at',)

    def clean_website(self):
        value = self.cleaned_data.get('website', '').strip()
        if any(c in value for c in ('<', '>', '\n', '\r')):
            raise forms.ValidationError('Enter a domain or simple website address.')
        return value

    def clean_logo(self):
        return validate_private_upload(self.cleaned_data.get('logo'), ('png', 'jpg', 'jpeg', 'webp'))

    def clean_signature(self):
        return validate_private_upload(self.cleaned_data.get('signature'), ('png', 'jpg', 'jpeg', 'webp'))


class StateProfileForm(forms.ModelForm):
    class Meta:
        model = StateProfile
        exclude = ('updated_at',)
        widgets = {'license_expiration': forms.DateInput(attrs={'type': 'date'})}

    def clean_license_document(self):
        return validate_private_upload(self.cleaned_data.get('license_document'), ('pdf', 'png', 'jpg', 'jpeg'))


class PaymentConfigurationForm(forms.ModelForm):
    # Displayed only as write-only inputs. Never display stored ciphertext.
    api_key = forms.CharField(required=False, strip=False, widget=forms.PasswordInput(render_value=False), label='Stripe secret API key')
    webhook_secret = forms.CharField(required=False, strip=False, widget=forms.PasswordInput(render_value=False), label='Stripe webhook signing secret')

    class Meta:
        model = PaymentConfiguration
        fields = ('stripe_mode', 'surcharge_percent', 'surcharge_policy', 'publishable_key', 'stripe_enabled')

    def clean_stripe_mode(self):
        mode = self.cleaned_data['stripe_mode']
        if mode != 'test':
            raise forms.ValidationError('Live Stripe processing is unavailable until the payments phase.')
        return mode

    def clean_stripe_enabled(self):
        if self.cleaned_data.get('stripe_enabled'):
            raise forms.ValidationError('Stripe processing is not enabled in this phase.')
        return False

    def save(self, commit=True):
        obj = super().save(commit=False)
        secret = (self.cleaned_data.get('api_key') or '').strip()
        webhook = (self.cleaned_data.get('webhook_secret') or '').strip()
        if secret:
            obj.encrypted_api_key = encrypt_secret(secret)
        if webhook:
            obj.encrypted_webhook_secret = encrypt_secret(webhook)
        obj.stripe_enabled = False
        if commit:
            obj.save()
            self.save_m2m()
        return obj


class SMTPConfigurationForm(forms.ModelForm):
    # ✅ Campo renombrado de 'password' → 'smtp_password'
    smtp_password = forms.CharField(required=False, strip=False, widget=forms.PasswordInput(render_value=False), label='SMTP password')

    class Meta:
        model = SMTPConfiguration
        fields = ('host', 'port', 'use_tls', 'use_ssl', 'from_email', 'username', 'from_name', 'reply_to', 'is_enabled')

    def clean(self):
        data = super().clean()
        if data.get('use_tls') and data.get('use_ssl'):
            raise forms.ValidationError('Enable either TLS or SSL, not both.')
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        # ✅ Referencia actualizada a 'smtp_password'
        secret = (self.cleaned_data.get('smtp_password') or '').strip()
        if secret:
            obj.encrypted_password = encrypt_secret(secret)
        if commit:
            obj.save()
            self.save_m2m()
        return obj


class SMTPTestForm(forms.Form):
    recipient = forms.EmailField(label='Recipient Email', widget=forms.EmailInput(attrs={
        'class': 'form-control', 'placeholder': 'customer@example.com'
    }))