from datetime import timedelta
from decimal import Decimal
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth import get_user_model
from apps.accounts.models import Role, Permission, RolePermission
from apps.clients.models import Client, Property
from apps.estimates.models import Estimate, EstimateLine
from apps.documents.models import EstimateDocument

class CommercialPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role=Role.objects.create(name='Commercial limited')
        cls.user=get_user_model().objects.create_user(username='comm-limited',password='Strong-Pass-1234',role=cls.role)
        cls.admin=get_user_model().objects.create_superuser(username='comm-admin',password='Strong-Pass-1234',email='admin@example.com')
        cls.customer=Client.objects.create(first_name='Jane',last_name='Doe',email='jane@example.com',created_by=cls.admin)
        cls.property=Property.objects.create(client=cls.customer,address='10 Main St',city='White Plains',state='NY',zip_code='10601')
        cls.estimate=Estimate.objects.create(number='PLG-TEST-0001',client=cls.customer,property=cls.property,title='Roof work',date=timezone.localdate(),valid_until=timezone.localdate()+timedelta(days=30),created_by=cls.admin)
        EstimateLine.objects.create(estimate=cls.estimate,description='Repair',kind='item',quantity=Decimal('2.00'),unit_price=Decimal('125.00'))

    def test_restricted_user_cannot_access_direct_urls(self):
        self.client.force_login(self.user)
        urls=[reverse('client-list'),reverse('client-detail',args=[self.customer.pk]),reverse('client-edit',args=[self.customer.pk]),reverse('estimate-list'),reverse('estimate-detail',args=[self.estimate.pk]),reverse('estimate-pdf',args=[self.estimate.pk]),reverse('estimate-send',args=[self.estimate.pk])]
        for url in urls:
            with self.subTest(url=url):
                response=self.client.post(url) if url.endswith('/send/') else self.client.get(url)
                self.assertEqual(response.status_code,403)

    def test_property_must_belong_to_client(self):
        other=Client.objects.create(first_name='Other',last_name='User',created_by=self.admin)
        from apps.estimates.forms import EstimateForm
        form=EstimateForm(data={'client':other.pk,'property':self.property.pk,'title':'Wrong owner','date':timezone.localdate().isoformat(),'valid_until':(timezone.localdate()+timedelta(days=20)).isoformat(),'payment_method':'cash','discount_percent':'0','tax_percent':'0'})
        self.assertFalse(form.is_valid())

    def test_estimate_amounts_are_server_calculated(self):
        self.assertEqual(self.estimate.subtotal,Decimal('250.00'))
        self.estimate.discount_percent=Decimal('20.00')
        self.estimate.tax_percent=Decimal('10')
        self.assertEqual(self.estimate.tax_amount,Decimal('20.00'))
        self.assertEqual(self.estimate.total,Decimal('220.00'))

    def test_view_only_role_cannot_send_or_download(self):
        for code in ('clients.view','estimates.view'):
            module,action=code.split('.')
            permission=Permission.objects.create(code=code,module=module,action=action,name=code)
            RolePermission.objects.create(role=self.role,permission=permission)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('estimate-detail',args=[self.estimate.pk])).status_code,200)
        self.assertEqual(self.client.get(reverse('estimate-pdf',args=[self.estimate.pk])).status_code,403)
        self.assertEqual(self.client.post(reverse('estimate-send',args=[self.estimate.pk])).status_code,403)

    def test_superuser_can_view_commercial_pages(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('client-list')).status_code,200)
        self.assertEqual(self.client.get(reverse('estimate-detail',args=[self.estimate.pk])).status_code,200)
