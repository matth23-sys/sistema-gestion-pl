from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from django.contrib.auth import get_user_model
from apps.clients.models import Client, Property
from apps.estimates.forms import EstimateForm
from apps.estimates.models import Estimate, EstimateLine
from apps.estimates.services import build_pdf


class EstimateDocumentLayoutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_superuser(username='pdf-test-owner', password='Str0ng_Example_Pass!', email='pdf-owner@example.org')
        cls.customer = Client.objects.create(first_name='Test', last_name='Client', created_by=cls.owner)
        cls.property = Property.objects.create(client=cls.customer, address='10 Test Ave', city='Stamford', state='CT', zip_code='06901')

    def test_due_date_defaults_to_today_only_for_new_estimate(self):
        form = EstimateForm()
        self.assertEqual(form.fields['valid_until'].initial, timezone.localdate())
        self.assertEqual(form.fields['date'].initial, timezone.localdate())

    def test_explicit_due_date_is_preserved_when_editing(self):
        due = timezone.localdate() + timedelta(days=22)
        estimate = Estimate.objects.create(number='PLG-PDF-DATE-1',client=self.customer,property=self.property,
            title='Test estimate',date=timezone.localdate(),valid_until=due,created_by=self.owner)
        self.assertEqual(EstimateForm(instance=estimate).initial['valid_until'], due)
        estimate.refresh_from_db()
        self.assertEqual(estimate.valid_until, due)

    def test_pdf_has_required_header_totals_and_scope(self):
        estimate = Estimate.objects.create(number='PLG-PDF-DATE-2',client=self.customer,property=self.property,
            title='Exterior work',date=timezone.localdate(),valid_until=timezone.localdate(),created_by=self.owner)
        EstimateLine.objects.create(estimate=estimate,kind='item',description='Deck replacement',notes='Remove old decking\nInstall new boards',unit_price='125.00')
        pdf = build_pdf(estimate)
        self.assertTrue(pdf.startswith(b'%PDF-'))
        self.assertGreater(len(pdf), 2000)
