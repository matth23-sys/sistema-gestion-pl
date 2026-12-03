from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from PIL import Image
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from apps.accounts.models import ProfileChallenge, UserProfile
from apps.clients.models import Client, Property
from apps.contracts.models import Contract
from apps.billing.models import BillingAccount, BillingInstallment, BillingPayment, BillingRefund
from apps.reviews.models import ReviewRequest

User=get_user_model()
CACHE={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache','LOCATION':'phase6-regression'}}

@override_settings(CACHES=CACHE)
class Phase6Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin=User.objects.create_superuser(username='p6admin',email='admin-p6@example.com',password='Phase6-Current-Strong!')
        cls.limited=User.objects.create_user(username='p6limited',email='limited-p6@example.com',password='Phase6-Current-Strong!')
        cls.customer=Client.objects.create(first_name='Jane',last_name='Owner',email='jane@example.com')
        prop=Property.objects.create(client=cls.customer,address='100 Main',city='New City',state='NY',zip_code='10956')
        contract=Contract.objects.create(number='CTR-P6',client=cls.customer,property=prop,title='Roof',status='signed',total=Decimal('20.60'))
        cls.account=BillingAccount.objects.create(number='BILL-P6',contract=contract,agreed_total=Decimal('20.60'))
        installment=BillingInstallment.objects.create(account=cls.account,kind='initial',amount=Decimal('10.00'),due_date=timezone.localdate())
        cls.payment=BillingPayment.objects.create(account=cls.account,installment=installment,method='stripe',status='confirmed',amount=Decimal('10.00'),confirmed_at=timezone.now())
        BillingRefund.objects.create(payment=cls.payment,amount=Decimal('1.00'),status='succeeded',reason='Test refund',processed_at=timezone.now())

    def setUp(self): cache.clear()

    def test_dashboard_financial_values_and_permissions(self):
        self.client.force_login(self.admin)
        response=self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code,200)
        cards={x['label']:x['value'] for x in response.context['cards']}
        self.assertEqual(cards['Net collected'],Decimal('9.00'))
        self.assertEqual(cards['Outstanding balance'],Decimal('11.60'))
        self.client.force_login(self.limited)
        response=self.client.get(reverse('dashboard'))
        self.assertNotIn('financial',response.context)
        self.assertNotContains(response,'Net collected')

    def test_profile_and_avatar_are_private_and_normalized(self):
        self.assertEqual(self.client.get(reverse('profile-avatar')).status_code,302)
        self.client.force_login(self.limited)
        output=BytesIO(); Image.new('RGB',(50,50),'blue').save(output,'PNG')
        response=self.client.post(reverse('my-profile'),{'first_name':'New','last_name':'Name','avatar':SimpleUploadedFile('profile.png',output.getvalue(),content_type='image/png'),'email':'attacker@example.com'})
        self.assertEqual(response.status_code,302)
        self.limited.refresh_from_db()
        self.assertEqual(self.limited.first_name,'New')
        self.assertEqual(self.limited.email,'limited-p6@example.com')
        self.assertTrue(UserProfile.objects.filter(user=self.limited).exists())
        response=self.client.get(reverse('profile-avatar'))
        self.assertEqual(response['Content-Type'],'image/jpeg')
        self.assertTrue(response.content.startswith(b'\xff\xd8'))

    @patch('apps.accounts.profile_views.send_company_email',return_value=1)
    @patch('apps.accounts.profile_views.create_code',return_value='123456')
    def test_password_change_requires_registered_email_code(self,code,send):
        self.client.force_login(self.limited)
        response=self.client.post(reverse('profile-start'),{'purpose':'password','current_password':'Phase6-Current-Strong!'})
        self.assertEqual(response.status_code,302)
        self.assertEqual(send.call_args.args[2],['limited-p6@example.com'])
        challenge=ProfileChallenge.objects.get(user=self.limited)
        self.assertNotEqual(challenge.old_code_hash,'123456')
        self.client.post(reverse('profile-confirm'),{'code':'000000','new_password':'Phase6-New-Strong-2027!','confirm_password':'Phase6-New-Strong-2027!'})
        self.limited.refresh_from_db(); self.assertTrue(self.limited.check_password('Phase6-Current-Strong!'))
        self.client.post(reverse('profile-confirm'),{'code':'123456','new_password':'Phase6-New-Strong-2027!','confirm_password':'Phase6-New-Strong-2027!'})
        self.limited.refresh_from_db(); self.assertTrue(self.limited.check_password('Phase6-New-Strong-2027!'))
        challenge.refresh_from_db(); self.assertTrue(challenge.consumed)

    @patch('apps.accounts.profile_views.send_company_email',return_value=1)
    @patch('apps.accounts.profile_views.create_code',side_effect=['123456','654321'])
    def test_email_change_requires_both_mailboxes(self,code,send):
        self.client.force_login(self.limited)
        self.client.post(reverse('profile-start'),{'purpose':'email','current_password':'Phase6-Current-Strong!','new_email':'new-p6@example.com'})
        self.assertEqual(send.call_count,2)
        self.client.post(reverse('profile-confirm'),{'code':'123456','new_email_code':'111111'})
        self.limited.refresh_from_db(); self.assertEqual(self.limited.email,'limited-p6@example.com')
        self.client.post(reverse('profile-confirm'),{'code':'123456','new_email_code':'654321'})
        self.limited.refresh_from_db(); self.assertEqual(self.limited.email,'new-p6@example.com')

    def test_login_rate_limit(self):
        for _ in range(8):
            self.assertEqual(self.client.post(reverse('login'),{'username':'p6limited','password':'wrong'}).status_code,200)
        self.assertEqual(self.client.post(reverse('login'),{'username':'p6limited','password':'wrong'}).status_code,429)

    @patch('apps.reviews.views.send_company_email',return_value=1)
    def test_review_email_and_duplicate_submission(self,send):
        self.client.force_login(self.limited)
        self.assertEqual(self.client.get(reverse('review-requests')).status_code,403)
        self.client.force_login(self.admin)
        response=self.client.get(reverse('review-requests'))
        self.assertEqual(response.status_code,200)
        token=response.context['form'].initial['token']
        data={'client':self.customer.pk,'subject':'Share your experience','message':'Tell us your honest experience.','review_url':'https://g.page/r/example/review','token':token}
        self.assertEqual(self.client.post(reverse('review-requests'),data).status_code,302)
        self.assertEqual(self.client.post(reverse('review-requests'),data).status_code,302)
        self.assertEqual(send.call_count,1)
        self.assertIn('Share your Google review',send.call_args.kwargs['html_body'])
        self.assertEqual(ReviewRequest.objects.get().status,'sent')

    @patch('apps.reviews.views.send_company_email',return_value=1)
    def test_review_link_is_fixed_even_when_post_is_tampered(self,send):
        fixed='https://share.google/hFxS6wqjTxVEqGYGS'
        self.client.force_login(self.admin)
        for submitted_url in (None,'https://example.com/untrusted'):
            with self.subTest(submitted_url=submitted_url):
                response=self.client.get(reverse('review-requests'))
                form=response.context['form']
                self.assertTrue(form.fields['review_url'].disabled)
                self.assertEqual(form['review_url'].value(),fixed)
                data={'client':self.customer.pk,'subject':'Share your experience','message':'Tell us your honest experience.','token':form.initial['token']}
                if submitted_url is not None:
                    data['review_url']=submitted_url
                self.assertEqual(self.client.post(reverse('review-requests'),data).status_code,302)
                self.assertIn(fixed,send.call_args.args[1])
                self.assertIn(f'href="{fixed}"',send.call_args.kwargs['html_body'])
                self.assertNotIn('example.com/untrusted',send.call_args.kwargs['html_body'])
        self.assertEqual(send.call_count,2)
        self.assertEqual(ReviewRequest.objects.filter(status='sent').count(),2)

    def test_appointments_requires_login(self):
        self.assertEqual(self.client.get(reverse('appointments')).status_code,302)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('appointments')),'https://calendar.app.google/ZMvsxmc67qiWCM9D7')
