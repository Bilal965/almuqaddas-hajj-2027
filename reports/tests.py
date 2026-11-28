"""Report calculation and Excel/PDF export tests."""
import datetime
from decimal import Decimal
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import CustomUser
from bookings.models import Booking
from hajis.models import Haji
from packages.models import Package
from payments.services import record_payment


@override_settings(
    STORAGES={
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    }
)
class ReportAndExportTests(TestCase):
    def setUp(self):
        self.accounts = CustomUser.objects.create_user(
            username='acct', password='Password123!', role=CustomUser.ROLE_ACCOUNTS_STAFF
        )
        self.booking_staff = CustomUser.objects.create_user(
            username='booker', password='Password123!', role=CustomUser.ROLE_BOOKING_STAFF
        )
        pkg = Package.objects.create(
            name='Economy Package',
            category=Package.CATEGORY_ECONOMY,
            duration='40 Days',
            standard_rate=Decimal('450000.00'),
        )
        haji = Haji.objects.create(
            full_name='Bilal', surname='Sheikh', contact_number='9820123456', full_address='Mumbai'
        )
        booking = Booking.objects.create(
            haji=haji,
            package=pkg,
            package_name_snapshot=pkg.name,
            package_rate_snapshot=pkg.standard_rate,
            agreement_amount=Decimal('450000.00'),
            room_sharing='5 Sharing (Quint)',
            booking_date=datetime.date.today(),
        )
        record_payment(
            booking=booking,
            payment_mode='Bank Transfer',
            transaction_date=datetime.date.today(),
            amount=Decimal('150000.00'),
            user=self.accounts,
            reference_no='UTR554433',
        )

    def test_all_report_types_and_exports(self):
        self.client.force_login(self.booking_staff)
        self.assertEqual(self.client.get(reverse('reports:hub')).status_code, 403)

        self.client.force_login(self.accounts)
        for rtype in ('daily', 'monthly', 'package', 'haji', 'pending', 'fully_paid', 'partially_paid', 'unpaid', 'reference'):
            resp = self.client.get(reverse('reports:hub'), {'type': rtype})
            self.assertEqual(resp.status_code, 200)

        # Excel Export (Payment Register & Report)
        xlsx_resp = self.client.get(reverse('reports:payment_register_excel'))
        self.assertEqual(xlsx_resp.status_code, 200)
        self.assertTrue(xlsx_resp.content.startswith(b'PK'))

        # PDF Export (Payment Register & Report)
        pdf_resp = self.client.get(reverse('reports:payment_register_pdf'))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b'%PDF-'))

        rep_pdf = self.client.get(reverse('reports:hub'), {'type': 'package', 'export': 'pdf'})
        self.assertEqual(rep_pdf.status_code, 200)
        self.assertTrue(rep_pdf.content.startswith(b'%PDF-'))
