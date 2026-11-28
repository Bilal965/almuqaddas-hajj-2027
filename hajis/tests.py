"""Haji registration, validation, historical package isolation, and dashboard tests."""
import datetime
from decimal import Decimal
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import CustomUser
from bookings.models import Booking
from hajis.models import Haji
from packages.models import Package


@override_settings(
    STORAGES={
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    }
)
class HajiModuleTests(TestCase):
    def setUp(self):
        self.manager = CustomUser.objects.create_user(
            username='mgr', password='Password123!', role=CustomUser.ROLE_MANAGER
        )
        self.booking_staff = CustomUser.objects.create_user(
            username='booker', password='Password123!', role=CustomUser.ROLE_BOOKING_STAFF
        )
        self.accounts_staff = CustomUser.objects.create_user(
            username='acct', password='Password123!', role=CustomUser.ROLE_ACCOUNTS_STAFF
        )
        self.pkg = Package.objects.create(
            name='Deluxe Long Package',
            category=Package.CATEGORY_DELUXE,
            duration='40 Days',
            standard_rate=Decimal('575000.00'),
        )

    def test_haji_registration_and_serial_increment(self):
        self.client.force_login(self.booking_staff)
        resp = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Mohammed Ahmed',
                'surname': 'Khan',
                'contact_number': '+91 9876543210',
                'emergency_contact_number': '+91 9876500000',
                'full_address': '123 Mohammed Ali Road, Mumbai',
                'passport_number': 'z1234567',
                'pan_number': 'abcde1234f',
                'aadhaar_number': '123456789012',
                'package': self.pkg.pk,
                'package_rate': '575000.00',
                'agreement_amount': '550000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': datetime.date.today().isoformat(),
                'booking_remarks': 'Ground floor preference',
            },
        )
        haji = Haji.objects.get(passport_number='Z1234567')
        self.assertRedirects(resp, reverse('hajis:detail', kwargs={'pk': haji.pk}))
        self.assertEqual(haji.serial_number, 1)
        self.assertEqual(haji.pan_number, 'ABCDE1234F')
        booking = haji.primary_booking
        self.assertEqual(booking.agreement_amount, Decimal('550000.00'))
        self.assertEqual(booking.package_rate_snapshot, Decimal('575000.00'))
        self.assertEqual(booking.pending_amount, Decimal('550000.00'))
        self.assertEqual(booking.payment_status, Booking.STATUS_UNPAID)

    def test_updating_package_rate_preserves_existing_booking_snapshot(self):
        haji = Haji.objects.create(
            full_name='Yusuf', surname='Patel', contact_number='9820011223', full_address='Surat'
        )
        booking = Booking.objects.create(
            haji=haji,
            package=self.pkg,
            package_name_snapshot=self.pkg.name,
            package_rate_snapshot=self.pkg.standard_rate,
            agreement_amount=Decimal('560000.00'),
            room_sharing='4 Sharing (Quad)',
            booking_date=datetime.date.today(),
        )
        self.pkg.standard_rate = Decimal('625000.00')
        self.pkg.save()

        booking.refresh_from_db()
        self.assertEqual(booking.package_rate_snapshot, Decimal('575000.00'))
        self.assertEqual(booking.agreement_amount, Decimal('560000.00'))

    def test_accounts_staff_cannot_create_or_edit_haji(self):
        haji = Haji.objects.create(
            full_name='Amina', surname='Shaikh', contact_number='9820099887', full_address='Pune'
        )
        self.client.force_login(self.accounts_staff)
        self.assertEqual(self.client.get(reverse('hajis:create')).status_code, 403)
        self.assertEqual(self.client.get(reverse('hajis:edit', kwargs={'pk': haji.pk})).status_code, 403)

    def test_soft_delete_rbac_and_dashboard_exclusion(self):
        haji = Haji.objects.create(
            full_name='Ibrahim', surname='Qureshi', contact_number='9820044556', full_address='Thane'
        )
        Booking.objects.create(
            haji=haji,
            package=self.pkg,
            package_name_snapshot=self.pkg.name,
            package_rate_snapshot=self.pkg.standard_rate,
            agreement_amount=Decimal('575000.00'),
        )

        # Booking staff cannot delete
        self.client.force_login(self.booking_staff)
        self.assertEqual(self.client.post(reverse('hajis:delete', kwargs={'pk': haji.pk})).status_code, 403)

        # Manager can soft delete
        self.client.force_login(self.manager)
        resp = self.client.post(reverse('hajis:delete', kwargs={'pk': haji.pk}))
        self.assertRedirects(resp, reverse('hajis:list'))
        self.assertEqual(Haji.objects.count(), 0)
        self.assertEqual(Haji.all_objects.count(), 1)

        dash_resp = self.client.get(reverse('dashboard'))
        self.assertEqual(dash_resp.context['total_registered_hajis'], 0)
        self.assertEqual(dash_resp.context['total_booking_amount'], Decimal('0.00'))

    def test_validation_rejects_invalid_pan_and_aadhaar(self):
        self.client.force_login(self.booking_staff)
        resp = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Test',
                'surname': 'User',
                'contact_number': '9876543210',
                'full_address': 'Mumbai',
                'pan_number': 'BADPAN',
                'aadhaar_number': '12345',
                'package': self.pkg.pk,
                'package_rate': '575000.00',
                'agreement_amount': '575000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': datetime.date.today().isoformat(),
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('pan_number', resp.context['form'].errors)
        self.assertIn('aadhaar_number', resp.context['form'].errors)

    def test_personal_passport_travel_registration_edit_and_validations(self):
        self.client.force_login(self.booking_staff)
        today = datetime.date.today()

        # Issue date later than expiry date must fail validation
        bad_resp = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Zayd',
                'surname': 'Merchant',
                'date_of_birth': '1975-05-15',
                'place_of_birth': 'Mumbai',
                'contact_number': '9876543210',
                'full_address': 'Mumbai',
                'passport_number': 'M9988112',
                'passport_issue_date': (today + datetime.timedelta(days=10)).isoformat(),
                'passport_expiry_date': today.isoformat(),
                'departure_place': 'Mumbai (BOM)',
                'arrival_place': 'Jeddah (JED)',
                'tentative_departure_date': (today + datetime.timedelta(days=30)).isoformat(),
                'tentative_arrival_date': (today + datetime.timedelta(days=20)).isoformat(),
                'package': self.pkg.pk,
                'package_rate': '575000.00',
                'agreement_amount': '575000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': today.isoformat(),
            },
        )
        self.assertEqual(bad_resp.status_code, 200)
        self.assertIn('passport_issue_date', bad_resp.context['form'].errors)
        self.assertIn('tentative_arrival_date', bad_resp.context['form'].errors)

        # Valid submission with all personal, passport & travel fields
        ok_resp = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Zayd',
                'surname': 'Merchant',
                'date_of_birth': '1975-05-15',
                'place_of_birth': 'Mumbai',
                'contact_number': '9876543210',
                'full_address': 'Mumbai',
                'passport_number': 'M9988112',
                'passport_issue_date': '2020-01-10',
                'passport_issue_place': 'Mumbai RPO',
                'passport_expiry_date': (today + datetime.timedelta(days=60)).isoformat(),
                'departure_place': 'Mumbai (BOM)',
                'arrival_place': 'Jeddah (JED)',
                'tentative_departure_date': (today + datetime.timedelta(days=30)).isoformat(),
                'tentative_arrival_date': (today + datetime.timedelta(days=31)).isoformat(),
                'package': self.pkg.pk,
                'package_rate': '575000.00',
                'agreement_amount': '575000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': today.isoformat(),
            },
        )
        haji = Haji.objects.get(passport_number='M9988112')
        self.assertRedirects(ok_resp, reverse('hajis:detail', kwargs={'pk': haji.pk}))
        self.assertEqual(haji.place_of_birth, 'Mumbai')
        self.assertEqual(haji.passport_issue_place, 'Mumbai RPO')
        self.assertEqual(haji.departure_place, 'Mumbai (BOM)')
        self.assertEqual(haji.passport_status_info['code'], 'EXPIRING_3M')

        # Update tentative travel schedule via travel_update endpoint
        upd_resp = self.client.post(
            reverse('hajis:travel_update', kwargs={'pk': haji.pk}),
            {
                'departure_place': 'Delhi (DEL)',
                'arrival_place': 'Madinah (MED)',
                'tentative_departure_date': (today + datetime.timedelta(days=40)).isoformat(),
                'tentative_arrival_date': (today + datetime.timedelta(days=41)).isoformat(),
            },
        )
        self.assertRedirects(upd_resp, reverse('hajis:detail', kwargs={'pk': haji.pk}))
        haji.refresh_from_db()
        self.assertEqual(haji.departure_place, 'Delhi (DEL)')
        self.assertEqual(haji.arrival_place, 'Madinah (MED)')

        # Accounts staff blocked from travel_update and sensitive fields masked on profile & exports
        self.client.force_login(self.accounts_staff)
        self.assertEqual(
            self.client.post(reverse('hajis:travel_update', kwargs={'pk': haji.pk}), {}).status_code,
            403,
        )
        profile_resp = self.client.get(reverse('hajis:detail', kwargs={'pk': haji.pk}))
        self.assertNotContains(profile_resp, 'Mumbai RPO')

    def test_dashboard_alerts_filters_and_directory_exports(self):
        today = datetime.date.today()
        h_expired = Haji.objects.create(
            full_name='Expired', surname='User', contact_number='9811111111', full_address='Pune',
            passport_number='E1111111', passport_expiry_date=today - datetime.timedelta(days=5),
            departure_place='Mumbai (BOM)', arrival_place='Jeddah (JED)',
            tentative_departure_date=today + datetime.timedelta(days=15),
        )
        h_3m = Haji.objects.create(
            full_name='Soon3M', surname='User', contact_number='9822222222', full_address='Surat',
            passport_number='T2222222', passport_expiry_date=today + datetime.timedelta(days=45),
            departure_place='Ahmedabad (AMD)', arrival_place='Madinah (MED)',
            tentative_arrival_date=today + datetime.timedelta(days=20),
        )
        h_6m = Haji.objects.create(
            full_name='Soon6M', surname='User', contact_number='9833333333', full_address='Delhi',
            passport_number='S3333333', passport_expiry_date=today + datetime.timedelta(days=140),
        )
        h_missing = Haji.objects.create(
            full_name='Missing', surname='Passport', contact_number='9844444444', full_address='Thane',
        )

        self.client.force_login(self.manager)
        dash = self.client.get(reverse('dashboard'))
        alerts = dash.context['alerts']
        self.assertEqual(alerts['expired_passports'], 1)
        self.assertEqual(alerts['expiring_3m'], 1)
        self.assertEqual(alerts['expiring_6m'], 2)  # <= 180d includes 3m + 6m
        self.assertEqual(alerts['missing_passport'], 1)
        self.assertEqual(alerts['upcoming_departures'], 1)
        self.assertEqual(alerts['upcoming_arrivals'], 1)

        # Filtering by passport status & travel fields
        resp_exp = self.client.get(reverse('hajis:list'), {'passport_status': 'EXPIRED'})
        self.assertEqual(list(resp_exp.context['page_obj']), [h_expired])

        resp_dep = self.client.get(reverse('hajis:list'), {'departure_place': 'Ahmedabad'})
        self.assertEqual(list(resp_dep.context['page_obj']), [h_3m])

        resp_arr = self.client.get(reverse('hajis:list'), {'arrival_place': 'Jeddah'})
        self.assertEqual(list(resp_arr.context['page_obj']), [h_expired])

        resp_tdate = self.client.get(
            reverse('hajis:list'),
            {'tentative_departure_date': (today + datetime.timedelta(days=15)).isoformat()},
        )
        self.assertEqual(list(resp_tdate.context['page_obj']), [h_expired])

        # Directory Excel/PDF exports & Single Haji Profile PDF export
        excel_resp = self.client.get(reverse('hajis:export_excel'))
        self.assertEqual(excel_resp.status_code, 200)
        self.assertTrue(excel_resp.content.startswith(b'PK'))

        pdf_resp = self.client.get(reverse('hajis:export_pdf'))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b'%PDF-'))

        profile_pdf = self.client.get(reverse('hajis:profile_pdf', kwargs={'pk': h_expired.pk}))
        self.assertEqual(profile_pdf.status_code, 200)
        self.assertTrue(profile_pdf.content.startswith(b'%PDF-'))
