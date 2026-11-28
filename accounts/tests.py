"""Tenant authentication, session, lockout throttling, and RBAC permission tests."""
from django.urls import reverse
from accounts.models import CustomUser
from audit.models import AuditLog
from tenant_core.test_utils import MultiTenantTestCase


class AuthenticationAndRBACTests(MultiTenantTestCase):
    def setUp(self):
        super().setUp()
        self.super_admin = CustomUser.objects.create_user(
            username='superadmin',
            email='admin@agency.test',
            password='StrongPassword123!',
            role=CustomUser.ROLE_COMPANY_ADMIN,
        )
        self.manager = CustomUser.objects.create_user(
            username='manager1',
            email='manager@agency.test',
            password='StrongPassword123!',
            role=CustomUser.ROLE_MANAGER,
        )
        self.booking_staff = CustomUser.objects.create_user(
            username='booking1',
            email='booking@agency.test',
            password='StrongPassword123!',
            role=CustomUser.ROLE_BOOKING_STAFF,
        )
        self.accounts_staff = CustomUser.objects.create_user(
            username='accounts1',
            email='accounts@agency.test',
            password='StrongPassword123!',
            role=CustomUser.ROLE_ACCOUNTS_STAFF,
        )
        self.operations_staff = CustomUser.objects.create_user(
            username='ops1',
            email='ops@agency.test',
            password='StrongPassword123!',
            role=CustomUser.ROLE_OPERATIONS_STAFF,
        )
        self.read_only = CustomUser.objects.create_user(
            username='readonly1',
            email='ro@agency.test',
            password='StrongPassword123!',
            role=CustomUser.ROLE_READ_ONLY,
        )

    def test_login_with_email_and_remember_me(self):
        resp = self.client.post(
            reverse('accounts:login'),
            {'identifier': 'manager@agency.test', 'password': 'StrongPassword123!', 'remember_me': 'on'},
        )
        self.assertRedirects(resp, reverse('dashboard'))
        self.assertGreater(self.client.session.get_expiry_age(), 3600 * 24)

    def test_login_lockout_after_failed_attempts(self):
        login_url = reverse('accounts:login')
        for _ in range(5):
            self.client.post(login_url, {'identifier': 'booking1', 'password': 'WrongPassword!'})

        self.booking_staff.refresh_from_db()
        self.assertTrue(self.booking_staff.is_locked)
        self.assertTrue(AuditLog.objects.filter(action='LOGIN_LOCKED', user=self.booking_staff).exists())

        resp = self.client.post(login_url, {'identifier': 'booking1', 'password': 'StrongPassword123!'})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.wsgi_request.user.is_authenticated)

    def test_company_admin_routes_restricted(self):
        for staff in (self.manager, self.booking_staff, self.accounts_staff, self.operations_staff, self.read_only):
            self.client.force_login(staff)
            self.assertEqual(self.client.get(reverse('accounts:user_list')).status_code, 403)
            self.assertEqual(self.client.get(reverse('audit:log_list')).status_code, 403)
            self.assertEqual(self.client.get(reverse('accounts:settings')).status_code, 403)

        self.client.force_login(self.super_admin)
        self.assertEqual(self.client.get(reverse('accounts:user_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('audit:log_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('accounts:settings')).status_code, 200)

    def test_password_change(self):
        self.client.force_login(self.booking_staff)
        resp = self.client.post(
            reverse('accounts:password_change'),
            {
                'old_password': 'StrongPassword123!',
                'new_password1': 'NewSecurePass456!',
                'new_password2': 'NewSecurePass456!',
            },
        )
        self.assertRedirects(resp, reverse('accounts:password_change'))
        self.booking_staff.refresh_from_db()
        self.assertTrue(self.booking_staff.check_password('NewSecurePass456!'))
