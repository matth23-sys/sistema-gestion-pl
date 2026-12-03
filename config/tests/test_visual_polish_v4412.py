from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse
from apps.contracts.forms import ContractSendForm
from apps.settings_app.models import CompanyProfile

LOGO = 'data:image/png;base64,dGVzdA=='


class VisualPolishTests(TestCase):
    def test_public_checkout_logo_without_login(self):
        CompanyProfile.objects.all().delete()
        CompanyProfile.objects.create(logo='company/logos/test.png')
        with patch('apps.settings_app.templatetags.company_branding._image_data_uri', return_value=LOGO):
            for result in ('success', 'cancelled'):
                response = self.client.get(reverse('billing-checkout-result', args=[result]))
                self.assertContains(response, LOGO)
                self.assertEqual(response['Cache-Control'], 'no-store')

    def test_receipt_logo_and_no_footer_notice(self):
        html = render_to_string('billing/receipt.html', {'logo': LOGO})
        self.assertIn(LOGO, html)
        self.assertIn('banner-logo', html)
        self.assertNotIn('This receipt confirms a recorded payment', html)
        self.assertNotIn('Stripe processing fees are business expenses', html)

    def test_receipt_falls_back_to_current_company_logo(self):
        CompanyProfile.objects.all().delete()
        CompanyProfile.objects.create(logo='company/logos/test.png')
        with patch('apps.settings_app.templatetags.company_branding._image_data_uri', return_value=LOGO):
            html = render_to_string('billing/receipt.html')
        self.assertIn(LOGO, html)

    def test_send_preview_keeps_addendum_without_visible_editor(self):
        form = ContractSendForm(initial={'state_addendum': 'Existing reviewed clause'})
        html = render_to_string('contracts/send_preview.html', {'form': form, 'contract': {'pk': 1}})
        self.assertIn('type="hidden" name="state_addendum"', html)
        self.assertIn('Existing reviewed clause', html)
        self.assertNotIn('Additional state notices (optional)', html)
        self.assertNotIn('Add only any extra reviewed wording', html)
        self.assertIn('name="notices_confirmed"', html)

    def test_sidebar_icons_and_no_projects(self):
        user = get_user_model().objects.create_superuser(username='visualtest', email='visual@example.com', password='Strong-password-2026')
        self.client.force_login(user)
        response = self.client.get(reverse('dashboard'))
        self.assertContains(response, 'sidebar-company-logo')
        self.assertContains(response, 'nav-icon')
        self.assertNotContains(response, '<span>Projects</span>')
        self.assertNotContains(response, '<span>Activity Log</span>')
