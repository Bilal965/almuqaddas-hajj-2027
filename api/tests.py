"""End-to-end tests for Mobile REST API v1: JWT Auth, Tenant Isolation, RBAC, Payments Idempotency, OCR, Welcome Kit OTP, Agreements & Bulk Import."""
import io
from decimal import Decimal
from unittest.mock import patch
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile

from accounts.models import CustomUser
from agents.models import Agent
from bookings.models import Booking
from hajis.models import Haji, WelcomeKitHandover
from packages.models import Package
from payments.models import PaymentTransaction
from platform_core.tenant_provisioning import TenantProvisioningService
from tenant_core.state import use_tenant
from tenant_core.test_utils import MultiTenantTestCase


def _make_sample_png():
    buf = io.BytesIO()
    img = Image.new('RGB', (120, 80), color=(240, 240, 240))
    img.save(buf, format='PNG')
    buf.seek(0)
    return buf.read()


class MobileRestApiTests(MultiTenantTestCase):
    def setUp(self):
        super().setUp()
        self.admin = CustomUser.objects.create_user(
            username='admin1',
            email='admin1@testagency.com',
            password='Password123!',
            role=CustomUser.ROLE_COMPANY_ADMIN,
        )
        self.accounts = CustomUser.objects.create_user(
            username='acct1',
            email='acct1@testagency.com',
            password='Password123!',
            role=CustomUser.ROLE_ACCOUNTS_STAFF,
        )
        self.readonly = CustomUser.objects.create_user(
            username='view1',
            email='view1@testagency.com',
            password='Password123!',
            role=CustomUser.ROLE_READ_ONLY,
        )
        self.pkg = Package.objects.create(
            name='Economy Umrah',
            category=Package.CATEGORY_ECONOMY,
            duration='15 Days',
            standard_rate=Decimal('95000.00'),
        )
        self.agent = Agent.objects.create(
            name='Tariq Agent',
            contact_number='9876500001',
        )

    def _login(self, username='admin1', password='Password123!', host=None):
        resp = self.client.post(
            '/api/v1/auth/login/',
            data={'username': username, 'password': password, 'platform': 'android', 'device_name': 'Pixel 9'},
            content_type='application/json',
            HTTP_HOST=host or self.tenant_host,
        )
        return resp

    def test_tenant_info_jwt_lifecycle_and_cross_tenant_isolation(self):
        # 1. Tenant info resolves branding cleanly
        info = self.client.get('/api/v1/auth/tenant-info/', HTTP_HOST=self.tenant_host)
        self.assertEqual(info.status_code, 200)
        self.assertEqual(info.json()['tenant']['slug'], self.tenant_slug)

        # 2. Login returns JWT tokens & user permissions
        login = self._login()
        self.assertEqual(login.status_code, 200)
        tokens = login.json()
        self.assertIn('access', tokens)
        self.assertIn('refresh', tokens)
        access = tokens['access']

        # 3. Access dashboard with Bearer token
        dash = self.client.get(
            '/api/v1/dashboard/',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {access}',
        )
        self.assertEqual(dash.status_code, 200)

        # 4. Cross-tenant isolation: token for Company A must be rejected on Company B
        company_b = TenantProvisioningService.provision_company(
            name='Second Travels',
            slug='secondco',
            subdomain='secondco',
            official_email='info@secondco.com',
            admin_username='admin2',
            admin_email='admin2@secondco.com',
            admin_password='Password123!',
        )
        host_b = company_b.domains.filter(is_verified=True).first().domain
        cross = self.client.get(
            '/api/v1/dashboard/',
            HTTP_HOST=host_b,
            HTTP_AUTHORIZATION=f'Bearer {access}',
        )
        self.assertEqual(cross.status_code, 401)

        # 5. Refresh rotation & logout revocation
        ref = self.client.post(
            '/api/v1/auth/refresh/',
            data={'refresh': tokens['refresh']},
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
        )
        self.assertEqual(ref.status_code, 200)
        new_tokens = ref.json()
        self.assertNotEqual(new_tokens['refresh'], tokens['refresh'])

        # Old refresh token cannot be reused
        reuse = self.client.post(
            '/api/v1/auth/refresh/',
            data={'refresh': tokens['refresh']},
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
        )
        self.assertEqual(reuse.status_code, 401)

        # Logout revokes new refresh token
        out = self.client.post(
            '/api/v1/auth/logout/',
            data={'refresh': new_tokens['refresh']},
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f"Bearer {new_tokens['access']}",
        )
        self.assertEqual(out.status_code, 200)

    def test_haji_optional_fields_rbac_and_payment_idempotency(self):
        admin_tok = self._login('admin1').json()['access']
        ro_tok = self._login('view1').json()['access']
        acct_tok = self._login('acct1').json()['access']

        # Read-only cannot register Haji
        ro_res = self.client.post(
            '/api/v1/hajis/',
            data={'full_name': 'Blocked', 'surname': 'User', 'contact_number': '9999900000'},
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {ro_tok}',
        )
        self.assertEqual(ro_res.status_code, 403)

        # Admin registers Haji WITHOUT PAN, Aadhaar, or Agent & WITH new Indian passport VA792612
        create_res = self.client.post(
            '/api/v1/hajis/',
            data={
                'full_name': 'Imran Siddiqui',
                'surname': 'Siddiqui',
                'contact_number': '+91 9811122334',
                'email': 'imran@example.com',
                'passport_number': 'va792612',
                'package_id': self.pkg.pk,
                'agreement_amount': '95000.00',
            },
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
        )
        self.assertEqual(create_res.status_code, 201, create_res.content)
        haji_data = create_res.json()
        self.assertEqual(haji_data['identity']['passport_number'], 'VA792612')
        haji_id = haji_data['id']

        # Accounts staff creates payment WITH Idempotency-Key (simulate double tap)
        pay_payload = {
            'haji_id': haji_id,
            'payment_mode': 'UPI',
            'amount': '25000.00',
            'reference_no': 'UPI-MOB-1001',
            'remarks': 'Mobile advance payment',
        }
        p1 = self.client.post(
            '/api/v1/payments/',
            data=pay_payload,
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {acct_tok}',
            HTTP_IDEMPOTENCY_KEY='mob-pay-uuid-001',
        )
        self.assertEqual(p1.status_code, 201, p1.content)
        p2 = self.client.post(
            '/api/v1/payments/',
            data=pay_payload,
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {acct_tok}',
            HTTP_IDEMPOTENCY_KEY='mob-pay-uuid-001',
        )
        self.assertEqual(p2.status_code, 201)
        self.assertEqual(p1.json()['id'], p2.json()['id'])
        self.assertEqual(PaymentTransaction.objects.filter(haji_id=haji_id).count(), 1)

        # Receipt PDF works
        pdf = self.client.get(
            f"/api/v1/payments/{p1.json()['id']}/receipt/pdf/",
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {acct_tok}',
        )
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')

    def test_documents_agreements_welcome_kit_otp_and_notifications(self):
        admin_tok = self._login('admin1').json()['access']
        haji = Haji.objects.create(
            full_name='Zaid Khan',
            surname='Khan',
            contact_number='9822233445',
            normalized_contact='919822233445',
            email='zaid@example.com',
            passport_number='V2792612',
        )

        # Upload image document (no OCR trigger needed or OCR mocked gracefully)
        png_bytes = _make_sample_png()
        doc_upload = self.client.post(
            '/api/v1/documents/',
            data={
                'haji_id': haji.pk,
                'document_type': 'PHOTO',
                'title': 'Passport Photo',
                'trigger_ocr': '0',
                'file': SimpleUploadedFile('photo.png', png_bytes, content_type='image/png'),
            },
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
        )
        self.assertEqual(doc_upload.status_code, 201, doc_upload.content)

        # Upload Model Agreement PDF
        pdf_bytes = b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF'
        agr = self.client.post(
            '/api/v1/agreements/',
            data={
                'haji_id': haji.pk,
                'title': 'Umrah Service Agreement',
                'agreement_number': 'AGR-MOB-01',
                'pdf_file': SimpleUploadedFile('agreement.pdf', pdf_bytes, content_type='application/pdf'),
            },
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
        )
        self.assertEqual(agr.status_code, 201, agr.content)

        # Welcome Kit OTP flow via mocked SMS provider
        class FakeSMS:
            name = 'fake_sms'

            def send_otp(self, **kwargs):
                FakeSMS.last_otp = kwargs['otp']
                return type('R', (), {'ok': True, 'provider_name': 'fake_sms', 'reference_id': 'MSG123', 'delivery_status': 'SENT', 'raw_response': {}, 'error': ''})()

        with patch('hajis.welcome_kit_otp.get_sms_provider', return_value=FakeSMS()):
            sent = self.client.post(
                f'/api/v1/hajis/{haji.pk}/welcome-kit/send-otp/',
                data={},
                content_type='application/json',
                HTTP_HOST=self.tenant_host,
                HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
            )
            self.assertEqual(sent.status_code, 200, sent.content)

            bad = self.client.post(
                f'/api/v1/hajis/{haji.pk}/welcome-kit/verify-otp/',
                data={'otp': '000000'},
                content_type='application/json',
                HTTP_HOST=self.tenant_host,
                HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
            )
            self.assertEqual(bad.status_code, 400)

            good = self.client.post(
                f'/api/v1/hajis/{haji.pk}/welcome-kit/verify-otp/',
                data={'otp': FakeSMS.last_otp, 'remarks': 'Delivered at branch'},
                content_type='application/json',
                HTTP_HOST=self.tenant_host,
                HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
            )
            self.assertEqual(good.status_code, 200, good.content)

        ho = WelcomeKitHandover.objects.get(haji=haji)
        self.assertEqual(ho.handover_status, WelcomeKitHandover.STATUS_DELIVERED)

        # Notifications & push token registration
        pt = self.client.post(
            '/api/v1/notifications/push-token/',
            data={'expo_push_token': 'ExponentPushToken[test123]', 'platform': 'android'},
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
        )
        self.assertEqual(pt.status_code, 200)
        notifs = self.client.get(
            '/api/v1/notifications/',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
        )
        self.assertEqual(notifs.status_code, 200)

    def test_bulk_import_and_reports_api(self):
        admin_tok = self._login('admin1').json()['access']
        csv_content = (
            'Full Name,Surname,Contact Number,Passport Number,Package Name,Agreement Amount,Agent Name\n'
            'Amina Begum,Begum,9833344556,V2792613,Economy Umrah,95000,Tariq Agent\n'
        ).encode('utf-8')
        up = self.client.post(
            '/api/v1/bulk-imports/upload/',
            data={'file': SimpleUploadedFile('hajis.csv', csv_content, content_type='text/csv')},
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
        )
        self.assertEqual(up.status_code, 201, up.content)
        batch_id = up.json()['id']

        confirm = self.client.post(
            f'/api/v1/bulk-imports/{batch_id}/confirm/',
            data={},
            content_type='application/json',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
        )
        self.assertEqual(confirm.status_code, 200, confirm.content)
        self.assertEqual(confirm.json()['imported_count'], 1)

        rep = self.client.get(
            '/api/v1/reports/?type=haji',
            HTTP_HOST=self.tenant_host,
            HTTP_AUTHORIZATION=f'Bearer {admin_tok}',
        )
        self.assertEqual(rep.status_code, 200)
        self.assertGreaterEqual(len(rep.json()['rows']), 1)
