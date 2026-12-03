from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from django.core.mail import EmailMultiAlternatives
from email.mime.image import MIMEImage
from apps.settings_app.email_service import CompanyEmail
from apps.clients.models import Client, Property
from apps.contracts.models import Contract
from apps.billing.models import BillingAccount, BillingInstallment, BillingPayment
from apps.billing.tasks import notify_payment_confirmation

class ReceiptBrandingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user=get_user_model().objects.create_superuser(username='receiptadmin',email='owner@example.com',password='Strong-password-2026')
        client=Client.objects.create(first_name='Test',last_name='Client',email='client@example.com')
        prop=Property.objects.create(client=client,address='100 Main',city='New City',state='NY',zip_code='10956')
        contract=Contract.objects.create(number='CTR-RECEIPT',client=client,property=prop,title='Roof',status='signed',total=Decimal('20.60'),created_by=cls.user)
        account=BillingAccount.objects.create(contract=contract,number='BILL-RECEIPT',agreed_total=Decimal('20.60'))
        installment=BillingInstallment.objects.create(account=account,kind='initial',amount=Decimal('10'),due_date=timezone.localdate())
        cls.payment=BillingPayment.objects.create(account=account,installment=installment,amount=Decimal('10'),method='stripe',status='confirmed',confirmed_at=timezone.now())

    @patch('apps.billing.receipts.receipt_pdf',return_value=b'%PDF-example')
    @patch('apps.billing.tasks.send_company_email',return_value=1)
    def test_confirmation_is_html_with_receipt_and_not_sent_twice(self,send,render_pdf):
        self.assertEqual(notify_payment_confirmation(self.payment.pk),2)
        self.assertEqual(notify_payment_confirmation(self.payment.pk),0)
        for call in send.call_args_list:
            self.assertIn('PAYMENT CONFIRMATION',call.kwargs['html_body'])
            self.assertIn('Your payment receipt is attached',call.kwargs['html_body'])
            self.assertEqual(call.kwargs['attachments'],[(f'PLG-RECEIPT-{self.payment.pk}.pdf',b'%PDF-example','application/pdf')])

    def test_logo_requires_authentication(self):
        self.assertEqual(self.client.get(reverse('company-brand-logo')).status_code,302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('company-brand-logo')).status_code,200)

    def test_mime_attachment_and_inline_logo_are_distinct(self):
        mail=CompanyEmail('Receipt','Plain','sender@example.com',['client@example.com'])
        mail.attach_alternative('<img src="cid:logo">','text/html')
        mail.inline_logo=MIMEImage(b'fake',_subtype='png')
        mail.inline_logo.add_header('Content-ID','<logo>')
        mail.attach('receipt.pdf',b'%PDF-example','application/pdf')
        root=mail.message()
        self.assertEqual(root.get_content_subtype(),'mixed')
        parts=list(root.walk())
        self.assertTrue(any(p.get_content_subtype()=='related' for p in parts))
        self.assertTrue(any(p.get_filename()=='receipt.pdf' and p.get_content_disposition()=='attachment' for p in parts))
