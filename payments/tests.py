"""Payment calculations, atomic updates, duplicate UTR validation, reversal, and receipt PDF tests."""
import datetime
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import CustomUser
from bookings.models import Booking
from hajis.models import Haji
from packages.models import Package
from payments.models import PaymentTransaction
from payments.services import record_payment, reverse_payment, update_payment


@override_settings(
    STORAGES={
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    }
)
class PaymentWorkflowTests(TestCase):
    def setUp(self):
        self.accounts = CustomUser.objects.create_user(
            username='acct', password='Password123!', role=CustomUser.ROLE_ACCOUNTS_STAFF
        )
        self.booking_staff = CustomUser.objects.create_user(
            username='booker', password='Password123!', role=CustomUser.ROLE_BOOKING_STAFF
        )
        self.pkg = Package.objects.create(
            name='Deluxe Package',
            category=Package.CATEGORY_DELUXE,
            duration='40 Days',
            standard_rate=Decimal('575000.00'),
        )
        self.haji = Haji.objects.create(
            full_name='Mohammed Ahmed',
            surname='Khan',
            contact_number='9820112233',
            full_address='Mumbai',
            passport_number='P9988776',
        )
        self.booking = Booking.objects.create(
            haji=self.haji,
            package=self.pkg,
            package_name_snapshot=self.pkg.name,
            package_rate_snapshot=self.pkg.standard_rate,
            agreement_amount=Decimal('500000.00'),
            room_sharing='4 Sharing (Quad)',
            booking_date=datetime.date.today(),
        )

    def test_payment_lifecycle_partial_full_overpaid_edit_reverse(self):
        # 1. Partial payment
        t1 = record_payment(
            booking=self.booking,
            payment_mode='Bank Transfer',
            transaction_date=datetime.date.today(),
            amount=Decimal('300000.00'),
            user=self.accounts,
            reference_no='UTR001',
        )
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.total_paid, Decimal('300000.00'))
        self.assertEqual(self.booking.pending_amount, Decimal('200000.00'))
        self.assertEqual(self.booking.payment_status, Booking.STATUS_PARTIALLY_PAID)

        # 2. Duplicate UTR rejected
        with self.assertRaises(ValidationError):
            record_payment(
                booking=self.booking,
                payment_mode='UPI',
                transaction_date=datetime.date.today(),
                amount=Decimal('10000.00'),
                user=self.accounts,
                reference_no='utr001',
            )

        # 3. Remaining payment -> Fully Paid
        t2 = record_payment(
            booking=self.booking,
            payment_mode='UPI',
            transaction_date=datetime.date.today(),
            amount=Decimal('200000.00'),
            user=self.accounts,
            reference_no='UPI002',
        )
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.total_paid, Decimal('500000.00'))
        self.assertEqual(self.booking.pending_amount, Decimal('0.00'))
        self.assertEqual(self.booking.payment_status, Booking.STATUS_FULLY_PAID)

        # 4. Edit t2 -> Overpaid
        update_payment(
            txn=t2,
            payment_mode='UPI',
            transaction_date=datetime.date.today(),
            amount=Decimal('225000.00'),
            user=self.accounts,
            reference_no='UPI002',
        )
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.total_paid, Decimal('525000.00'))
        self.assertEqual(self.booking.pending_amount, Decimal('-25000.00'))
        self.assertEqual(self.booking.payment_status, Booking.STATUS_OVERPAID)

        # 5. Reverse t2 -> back to Partially Paid, transaction retained
        reverse_payment(t2, 'Entered extra amount by mistake', self.accounts)
        t2.refresh_from_db()
        self.booking.refresh_from_db()
        self.assertEqual(t2.status, PaymentTransaction.STATUS_REVERSED)
        self.assertEqual(self.booking.total_paid, Decimal('300000.00'))
        self.assertEqual(self.booking.pending_amount, Decimal('200000.00'))
        self.assertEqual(self.booking.payment_status, Booking.STATUS_PARTIALLY_PAID)

    def test_booking_staff_cannot_manage_payments(self):
        txn = record_payment(
            booking=self.booking,
            payment_mode='Cash',
            transaction_date=datetime.date.today(),
            amount=Decimal('50000.00'),
            user=self.accounts,
        )
        self.client.force_login(self.booking_staff)
        self.assertEqual(self.client.get(reverse('payments:add')).status_code, 403)
        self.assertEqual(self.client.get(reverse('payments:edit', kwargs={'pk': txn.pk})).status_code, 403)
        self.assertEqual(self.client.get(reverse('payments:reverse', kwargs={'pk': txn.pk})).status_code, 403)

    def test_receipt_pdf_generation(self):
        txn = record_payment(
            booking=self.booking,
            payment_mode='Bank Transfer',
            transaction_date=datetime.date.today(),
            amount=Decimal('150000.00'),
            user=self.accounts,
            reference_no='UTR778899',
        )
        self.client.force_login(self.accounts)
        resp = self.client.get(reverse('payments:receipt_pdf', kwargs={'pk': txn.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertTrue(resp.content.startswith(b'%PDF-'))
