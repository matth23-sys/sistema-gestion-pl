from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase
from django.utils import timezone
from django.urls import reverse
from django.core.files.base import ContentFile
from django.contrib.auth import get_user_model
from apps.clients.models import Client, Property
from apps.estimates.models import Estimate, EstimateReviewLink
from apps.estimates.review_service import create_review_link, token_digest
from apps.documents.models import EstimateDocument

class PublicEstimateReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user=get_user_model().objects.create_superuser(username='review-admin', email='admin@example.com', password='Pass123456')
        customer=Client.objects.create(first_name='John',last_name='Test',email='john@example.com', created_by=user)
        property=Property.objects.create(client=customer,address='10 Main',city='White Plains',state='NY',zip_code='10601')
        cls.estimate=Estimate.objects.create(number='PLG-PUBLIC-1',client=customer,property=property,date=timezone.localdate(),valid_until=timezone.localdate()+timedelta(days=7),title='Roof estimate',status='sent',created_by=user)
        cls.pdf=EstimateDocument(estimate=cls.estimate,kind='pdf',original_name='test.pdf',version=1,uploaded_by=user)
        cls.pdf.file.save('test.pdf',ContentFile(b'%PDF-1.4\ntest'),save=False)
        cls.pdf.save()

    def make_link(self):
        return create_review_link(self.estimate,self.pdf,'john@example.com')

    def test_public_pdf_requires_valid_active_token(self):
        link,token=self.make_link()
        self.assertEqual(self.client.get(reverse('estimate-public-review',args=[token])).status_code,404)
        link.is_active=True;link.save(update_fields=['is_active'])
        self.assertEqual(self.client.get(reverse('estimate-public-review',args=[token])).status_code,200)
        response=self.client.get(reverse('estimate-public-pdf',args=[token]))
        self.assertEqual(response.status_code,200)
        self.assertIn('inline',response['Content-Disposition'])
        self.assertEqual(self.client.get(reverse('estimate-public-review',args=['invalid-token'])).status_code,404)

    @patch('apps.estimates.views.notify_company')
    def test_approval_once_and_audit(self, mock_notify):
        link,token=self.make_link();link.is_active=True;link.save(update_fields=['is_active'])
        url=reverse('estimate-public-review',args=[token])
        self.assertEqual(self.client.post(url,{'action':'approve'}).status_code,302)
        self.estimate.refresh_from_db();link.refresh_from_db()
        self.assertEqual(self.estimate.status,'accepted')
        self.assertEqual(link.decision,'approved')
        from apps.invoices.models import Invoice
        self.assertEqual(Invoice.objects.filter(source_estimate=self.estimate,status='draft').count(),1)
        self.assertEqual(self.client.post(url,{'action':'approve'}).status_code,409)
        mock_notify.assert_called_once()

    @patch('apps.estimates.views.notify_company')
    def test_change_request_validation(self,mock_notify):
        link,token=self.make_link();link.is_active=True;link.save(update_fields=['is_active'])
        url=reverse('estimate-public-review',args=[token])
        self.assertEqual(self.client.post(url,{'action':'changes','change_request':'no'}).status_code,400)
        self.assertEqual(self.client.post(url,{'action':'changes','change_request':'Please replace the gutters'}).status_code,302)
        self.estimate.refresh_from_db();link.refresh_from_db()
        self.assertEqual(self.estimate.status,'changes_requested')
        self.assertEqual(link.change_request,'Please replace the gutters')
        mock_notify.assert_called_once()

    def test_expired_link_cannot_be_approved(self):
        link,token=self.make_link();link.is_active=True;link.expires_at=timezone.now()-timedelta(seconds=1);link.save(update_fields=['is_active','expires_at'])
        self.assertEqual(self.client.post(reverse('estimate-public-review',args=[token]),{'action':'approve'}).status_code,409)
