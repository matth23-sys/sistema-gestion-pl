from unittest.mock import patch
from cryptography.fernet import Fernet
from django.test import TestCase, override_settings
from django.core.exceptions import ImproperlyConfigured
from apps.settings_app.forms import PaymentConfigurationForm, SMTPConfigurationForm
from apps.settings_app.models import PaymentConfiguration, SMTPConfiguration
from apps.settings_app.email_service import send_company_email
from apps.settings_app.secrets import decrypt_secret

KEY = Fernet.generate_key().decode()


@override_settings(FIELD_ENCRYPTION_KEY=KEY)
class ProviderSettingsTests(TestCase):
    def test_smtp_password_encrypted_and_blank_keeps_saved(self):
        form = SMTPConfigurationForm(data={'host': 'smtp.example.com', 'port': 587,
            'username': 'smtp-user', 'use_tls': 'on', 'from_email': 'info@example.com',
            'is_enabled': 'on', 'smtp_password': 'secret-value'})
        self.assertTrue(form.is_valid(), form.errors)
        config = form.save()
        self.assertNotIn('secret-value', config.encrypted_password)
        self.assertEqual(decrypt_secret(config.encrypted_password), 'secret-value')
        form = SMTPConfigurationForm(data={'host': 'smtp.example.com', 'port': 587,
            'username': 'smtp-user', 'use_tls': 'on', 'from_email': 'info@example.com',
            'is_enabled': 'on', 'smtp_password': ''}, instance=config)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().encrypted_password, config.encrypted_password)

    def test_tls_and_ssl_are_mutually_exclusive(self):
        form = SMTPConfigurationForm(data={'port': 587, 'use_tls': 'on', 'use_ssl': 'on'})
        self.assertFalse(form.is_valid())

    def test_stripe_key_encrypted_processing_blocked(self):
        form = PaymentConfigurationForm(data={'stripe_mode': 'test',
            'publishable_key': 'pk_test_example', 'api_key': 'sk_test_example',
            'webhook_secret': 'whsec_example', 'surcharge_percent': '2.90'})
        self.assertTrue(form.is_valid(), form.errors)
        config = form.save()
        self.assertEqual(decrypt_secret(config.encrypted_api_key), 'sk_test_example')
        self.assertNotIn('sk_test_example', config.encrypted_api_key)
        self.assertFalse(config.stripe_enabled)
        form = PaymentConfigurationForm(data={'stripe_mode': 'test',
            'stripe_enabled': 'on', 'surcharge_percent': '2.90'})
        self.assertFalse(form.is_valid())

    @patch('apps.settings_app.email_service.get_connection')
    @patch('apps.settings_app.email_service.EmailMessage')
    def test_company_email_uses_saved_smtp(self, message, connection):
        obj = SMTPConfiguration(host='smtp.example.com', port=587,
            from_email='info@example.com', username='user', use_tls=True,
            is_enabled=True)
        from apps.settings_app.secrets import encrypt_secret
        obj.encrypted_password = encrypt_secret('pwd')
        obj.save()
        message.return_value.send.return_value = 1
        self.assertEqual(send_company_email('Test', 'Body', ['destination@example.com']), 1)
        self.assertEqual(connection.call_args.kwargs['password'], 'pwd')
        self.assertEqual(message.call_args.args[3], ['destination@example.com'])

    @override_settings(FIELD_ENCRYPTION_KEY='')
    def test_no_key_prevents_storage(self):
        form = SMTPConfigurationForm(data={'host': 'smtp.example.com', 'port': 587,
            'from_email': 'info@example.com', 'smtp_password': 'pwd'})
        self.assertTrue(form.is_valid(), form.errors)
        with self.assertRaises(ImproperlyConfigured):
            form.save()
