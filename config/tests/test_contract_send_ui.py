from datetime import timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from apps.clients.models import Client, Property
from apps.contracts.models import Contract, ContractLine
from apps.contracts.forms import ContractSendForm, DEFAULT_CONTRACT_MESSAGE
from apps.contracts.services import build_snapshot
from django.template.loader import render_to_string


class ContractSendUITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(username='send-test-user',email='u@example.org',password='Pass123456')
        cls.client_obj = Client.objects.create(first_name='Sample',last_name='Customer',email='c@example.org',created_by=cls.user)
        cls.prop = Property.objects.create(client=cls.client_obj,address='1 Main St',city='West Harrison',state='NY',zip_code='10604')
        cls.contract = Contract.objects.create(number='CTR-TEST-SEND-UI',client=cls.client_obj,property=cls.prop,
            title='Roof work',scope='Roof repair',payment_terms='Deposit and final payment',
            subtotal=Decimal('100'),total=Decimal('100'),deposit_amount=Decimal('25'),completion_date=timezone.localdate()+timedelta(days=30),
            issued_on=timezone.localdate(),expires_on=timezone.localdate()+timedelta(days=10),created_by=cls.user)
        ContractLine.objects.create(contract=cls.contract,description='Labor',unit_price=Decimal('100'))

    def test_contract_editor_and_preview_render(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('contract-edit',args=[self.contract.pk])).status_code,200)
        self.assertEqual(self.client.get(reverse('contract-send-preview',args=[self.contract.pk])).status_code,200)

    def test_state_notice_is_automatically_selected(self):
        # State terms belong to the immutable snapshot; no manual re-entry is needed.
        snapshot = build_snapshot(self.contract)
        self.assertIn('NEW YORK', snapshot['state_addendum'])
        self.assertIn('Right to Cancel', snapshot['state_addendum'])

    def test_no_confirmation_does_not_send(self):
        form = ContractSendForm(data={'recipients':'c@example.org','subject':'Contract Review & Approval',
            'message':'Hi'})
        self.assertFalse(form.is_valid())
        self.assertIn('notices_confirmed',form.errors)
        self.client.force_login(self.user)
        response=self.client.post(reverse('contract-send',args=[self.contract.pk]),{
            'recipients':'c@example.org','subject':'Contract Review & Approval','message':'Hi'})
        self.assertEqual(response.status_code,400)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status,'draft')

    def test_missing_https_origin_returns_validation_not_server_error(self):
        from unittest.mock import patch
        self.client.force_login(self.user)
        with patch('apps.contracts.views.services.public_origin',side_effect=ValueError('HTTPS is required')):
            response = self.client.post(reverse('contract-send',args=[self.contract.pk]),{
                'recipients':'c@example.org','subject':'Contract Review & Approval',
                'message':DEFAULT_CONTRACT_MESSAGE,'notices_confirmed':'on'})
        self.assertEqual(response.status_code,400)
        self.assertContains(response,'public HTTPS signing URL',status_code=400)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status,'draft')

    def test_template_email_renders_with_corporate_style(self):
        html=render_to_string('emails/contract_sent.html',{
            'contract':self.contract,'message':DEFAULT_CONTRACT_MESSAGE,
            'url':'https://example.org/review','company':None,'logo_cid':''})
        self.assertIn('Review &amp; Sign Contract',html)
        self.assertIn('#102137',html)
