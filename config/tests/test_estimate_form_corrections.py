from decimal import Decimal
from datetime import timedelta

from django.test import TestCase
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.template.loader import get_template

from apps.clients.models import Client, Property
from apps.estimates.forms import EstimateForm, EstimateLineFormSet
from apps.estimates.models import Estimate, EstimateLine


class EstimateFormCorrectionTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(
            username='newtestowner',
            password='test123secure!',
            email='new@example.org'
        )

        # ⚠️ IMPORTANTE:
        # No usar "cls.client" porque django.test.TestCase
        # reserva ese nombre para el cliente HTTP de pruebas.
        # Usamos "cls.customer" para el Client del negocio.
        cls.customer = Client.objects.create(
            first_name='Customer',
            last_name='Test',
            created_by=cls.user
        )

        cls.property_obj = Property.objects.create(
            client=cls.customer,
            address='11 Main Street',
            city='Stamford',
            state='CT',
            zip_code='06901'
        )

    def test_no_blank_lines_for_new_document(self):
        self.assertEqual(
            EstimateLineFormSet(
                instance=Estimate(),
                prefix='lines'
            ).total_form_count(),
            0
        )

    def test_edit_only_shows_saved_lines(self):
        estimate = Estimate.objects.create(
            number='PLG-TEST-EDIT',
            client=self.customer,          # ← renombrado
            property=self.property_obj,
            title='Work',
            date=timezone.localdate(),
            valid_until=timezone.localdate(),
            created_by=self.user
        )

        EstimateLine.objects.create(
            estimate=estimate,
            description='Roof repair',
            unit_price='500'
        )

        self.assertEqual(
            EstimateLineFormSet(
                instance=estimate,
                prefix='lines'
            ).total_form_count(),
            1
        )

    def test_discount_and_tax_are_percentages(self):
        estimate = Estimate.objects.create(
            number='PLG-TEST-PCT',
            client=self.customer,          # ← renombrado
            property=self.property_obj,
            title='Work',
            date=timezone.localdate(),
            valid_until=timezone.localdate(),
            created_by=self.user,
            discount_percent=Decimal('10.00'),
            tax_percent=Decimal('8.00')
        )

        EstimateLine.objects.create(
            estimate=estimate,
            description='Roof repair',
            quantity=2,
            unit_price='100'
        )

        self.assertEqual(estimate.subtotal, Decimal('200.00'))
        self.assertEqual(estimate.discount_amount, Decimal('20.00'))
        self.assertEqual(estimate.tax_amount, Decimal('14.40'))
        self.assertEqual(estimate.total, Decimal('194.40'))

        self.assertNotIn(
            'sort_order',
            EstimateLineFormSet.form.base_fields
        )

    def test_due_date_not_replaced_on_edit(self):
        due = timezone.localdate() + timedelta(days=30)

        estimate = Estimate.objects.create(
            number='PLG-TEST-DUE',
            client=self.customer,          # ← renombrado
            property=self.property_obj,
            title='Work',
            date=timezone.localdate(),
            valid_until=due,
            created_by=self.user
        )

        self.assertEqual(
            EstimateForm(instance=estimate).initial['valid_until'],
            due
        )

    def test_pdf_template_uses_prolegacy_colors(self):
        template_source = get_template(
            'pdf/estimate.html'
        ).template.source

        self.assertIn('#14283f', template_source)
        self.assertIn('#b89352', template_source)
        self.assertNotIn('#c52430', template_source)
        self.assertNotIn('photo.caption', template_source)