from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from apps.accounts.models import Role, Permission, RolePermission
from apps.audit.models import ActivityEvent
from apps.settings_app.models import CompanyProfile

User = get_user_model()


class AuthorizationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role = Role.objects.create(name='Restricted')
        cls.user = User.objects.create_user(username='restricted', email='restricted@example.com', password='test-password-Strong-123', role=cls.role)
        cls.other = User.objects.create_user(username='other', email='other@example.com', password='test-password-Strong-123')
        cls.superuser = User.objects.create_superuser(username='root-test', email='root@example.com', password='test-password-Strong-123')
        cls.permission = Permission.objects.create(code='users.view', module='users', action='view', name='View users')

    def test_anonymous_redirected(self):
        self.assertEqual(self.client.get(reverse('users-list')).status_code, 302)

    def test_restricted_user_direct_urls_are_403(self):
        self.client.force_login(self.user)
        urls = [reverse('users-list'), reverse('users-create'), reverse('users-edit', args=[self.other.pk]), reverse('roles-list'), reverse('settings-home'), reverse('audit-list')]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_restricted_user_direct_post_is_403(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(reverse('users-toggle', args=[self.other.pk])).status_code, 403)

    def test_permission_granted_access(self):
        RolePermission.objects.create(role=self.role, permission=self.permission)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('users-list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('users-create')).status_code, 403)

    def test_deactivated_role_denies_access(self):
        RolePermission.objects.create(role=self.role, permission=self.permission)
        self.role.is_active = False
        self.role.save()
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('users-list')).status_code, 403)

    def test_superuser_authorized(self):
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(reverse('users-list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('settings-home')).status_code, 200)

    def test_cannot_deactivate_self(self):
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.post(reverse('users-toggle', args=[self.superuser.pk])).status_code, 403)

    def test_audited_user_creation(self):
        self.client.force_login(self.superuser)
        response = self.client.post(reverse('users-create'), {'username': 'newstaff', 'email': 'newstaff@example.com', 'password1': 'A-Strong-Password-123', 'password2': 'A-Strong-Password-123', 'is_active': 'on'})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ActivityEvent.objects.filter(action='users.create', target_id=str(User.objects.get(username='newstaff').pk)).exists())

    def test_private_company_file_not_public(self):
        profile = CompanyProfile.objects.create(name='Pro Legacy Corp')
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('settings-private-file', args=['company-logo', profile.pk])).status_code, 403)

    def test_stripe_requires_extra_permission(self):
        Permission.objects.create(code='settings.edit', module='settings', action='edit', name='Edit settings')
        RolePermission.objects.create(role=self.role, permission=Permission.objects.get(code='settings.edit'))
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('settings-edit', args=['stripe'])).status_code, 403)

    def test_user_cannot_change_own_role_through_edit_form(self):
        edit_perm = Permission.objects.create(code='users.edit', module='users', action='edit', name='Edit users')
        RolePermission.objects.create(role=self.role, permission=edit_perm)
        privileged_role = Role.objects.create(name='Finance Admin')
        self.client.force_login(self.user)
        self.client.post(reverse('users-edit', args=[self.user.pk]), {
            'username': self.user.username,
            'email': self.user.email,
            'role': privileged_role.pk,
            'is_active': 'on',
        })
        self.user.refresh_from_db()
        self.assertEqual(self.user.role_id, self.role.pk)

    def test_only_superuser_can_enter_django_admin(self):
        self.user.is_staff = True
        self.user.save(update_fields=['is_staff'])
        self.client.force_login(self.user)
        self.assertNotEqual(self.client.get('/admin/').status_code, 200)


    def test_login_with_email(self):
        response = self.client.post(reverse('login'), {'username': 'restricted@example.com', 'password': 'test-password-Strong-123'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(str(self.client.session['_auth_user_id']), str(self.user.pk))
