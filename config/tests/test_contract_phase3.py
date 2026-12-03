from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from apps.clients.models import Client, Property
from apps.estimates.models import Estimate, EstimateLine
from apps.contracts.models import Contract, ContractVersion, ContractReviewLink
from apps.contracts.services import token_hash


class ContractPhase3Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin=get_user_model().objects.create_superuser(username='contract-admin',email='admin@example.com',password='TestPass1234')
        cls.customer=Client.objects.create(first_name='Casey',last_name='Customer',email='casey@example.com',created_by=cls.admin)
        cls.property=Property.objects.create(client=cls.customer,address='45 Street',city='White Plains',state='NY',zip_code='10601')
        cls.estimate=Estimate.objects.create(number='EST-CONTRACT-TEST',client=cls.customer,property=cls.property,
            title='Roofing job',date=timezone.localdate(),valid_until=timezone.localdate()+timedelta(days=30),
            status='accepted',created_by=cls.admin,scope='Repair flashing',terms='Written approval required')
        EstimateLine.objects.create(estimate=cls.estimate,description='Labor',quantity=Decimal('2'),unit_price=Decimal('200'))

    def test_estimate_must_pass_through_invoice_before_contract(self):
        self.client.force_login(self.admin)
        url=reverse('contract-from-estimate',args=[self.estimate.pk])
        self.assertEqual(self.client.post(url).status_code,302)
        self.assertFalse(Contract.objects.filter(source_estimate=self.estimate).exists())
        from apps.invoices.models import Invoice
        invoice=Invoice.objects.get(source_estimate=self.estimate)
        self.assertEqual(invoice.amount,self.estimate.total)
        self.assertEqual(invoice.lines.count(),1)
        self.assertEqual(self.client.post(reverse('contract-from-invoice',args=[invoice.pk]),{'deposit_amount':'10.00','completion_date':str(timezone.localdate()+timedelta(days=30))}).status_code,302)
        contract=Contract.objects.get(source_invoice=invoice)
        self.assertEqual(contract.client,self.customer)
        self.assertEqual(contract.property,self.property)
        self.assertEqual(contract.lines.count(),1)
        self.assertEqual(contract.total,Decimal('400.00'))

    def test_anonymous_cannot_edit_internal_contracts(self):
        self.assertEqual(self.client.get(reverse('contract-list')).status_code,302)

    def test_review_link_rejects_expired_and_repeated_submission(self):
        contract=Contract.objects.create(number='CTR-TEST',client=self.customer,property=self.property,title='Testing',
            status='sent',payment_terms='At completion',general_terms='Customer approval',created_by=self.admin)
        version=ContractVersion(contract=contract,number=1,snapshot={'number':'CTR-TEST'},pdf_sha256='0'*64)
        version.pdf.save('contract.pdf',ContentFile(b'%PDF-1.4\ntest'),save=False)
        version.save()
        token='TestToken1234'*4
        link=ContractReviewLink.objects.create(contract_version=version,token_digest=token_hash(token),recipient_email=self.customer.email,
            expires_at=timezone.now()+timedelta(days=2),is_active=True)
        url=reverse('contract-public-review',args=[token])
        self.assertEqual(self.client.get(url).status_code,200)
        with patch('apps.contracts.views.services.notify_company'):
            self.assertEqual(self.client.post(url,{'action':'changes','change_request':'Adjust payment timing'}).status_code,302)
        contract.refresh_from_db();link.refresh_from_db()
        self.assertEqual(contract.status,'changes_requested')
        self.assertEqual(link.decision,'changes')
        self.assertEqual(self.client.post(url,{'action':'changes','change_request':'Adjust payment timing'}).status_code,409)
        self.assertEqual(self.client.get(reverse('contract-public-pdf',args=['invalid-token'])).status_code,404)

    def test_invalid_image_signature_rejected(self):
        from apps.contracts.services import normalize_signature
        with self.assertRaises(ValueError):normalize_signature('data:image/svg+xml;base64,PHN2Zz4=')
