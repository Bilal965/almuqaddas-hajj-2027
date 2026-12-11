"""Haji registration, structured address, verification checklist, alerts, and export tests."""
import datetime
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from accounts.models import CustomUser
from agents.models import Agent
from audit.models import AuditLog
from bookings.models import Booking
from documents.models import HajiDocument
from hajis.models import Haji
from hajis.validators import (
    DUPLICATE_AADHAAR_MSG,
    DUPLICATE_CONTACT_MSG,
    DUPLICATE_PAN_MSG,
    DUPLICATE_PASSPORT_MSG,
)
from packages.models import Package
from platform_core.tenant_provisioning import TenantProvisioningService
from tenant_core.state import use_tenant
from tenant_core.test_utils import MultiTenantTestCase


class HajiModuleTests(MultiTenantTestCase):
    def setUp(self):
        super().setUp()
        self.manager = CustomUser.objects.create_user(
            username='mgr', password='Password123!', role=CustomUser.ROLE_MANAGER
        )
        self.booking_staff = CustomUser.objects.create_user(
            username='booker', password='Password123!', role=CustomUser.ROLE_BOOKING_STAFF
        )
        self.accounts_staff = CustomUser.objects.create_user(
            username='acct', password='Password123!', role=CustomUser.ROLE_ACCOUNTS_STAFF
        )
        self.ops_staff = CustomUser.objects.create_user(
            username='ops', password='Password123!', role=CustomUser.ROLE_OPERATIONS_STAFF
        )
        self.pkg = Package.objects.create(
            name='Deluxe Long Package',
            category=Package.CATEGORY_DELUXE,
            duration='40 Days',
            standard_rate=Decimal('575000.00'),
        )
        self.agent = Agent.objects.create(
            name='Tariq Lead Agent',
            contact_number='+91 9820012345',
            agency_name='Al-Muqaddas Desk',
        )

    def test_haji_registration_structured_address_and_serial_increment(self):
        self.client.force_login(self.booking_staff)
        resp = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Mohammed Ahmed',
                'surname': 'Khan',
                'contact_number': '+91 9876543210',
                'emergency_contact_number': '+91 9876500000',
                'house_number': '45',
                'floor_number': '2nd Floor',
                'street_building': 'Al Ezz Shopping Arcade',
                'area_locality': 'Bhendi Bazar',
                'city': 'Mumbai',
                'state': 'Maharashtra',
                'pin_code': '400003',
                'country': 'India',
                'passport_number': 'z1234567',
                'pan_number': 'abcde1234f',
                'aadhaar_number': '123456789012',
                'aadhaar_linked_status': 'YES',
                'pan_linked_status': 'PENDING',
                'agent': self.agent.pk,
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
        self.assertEqual(
            haji.formatted_address,
            '45, 2nd Floor, Al Ezz Shopping Arcade,\nBhendi Bazar, Mumbai,\nMaharashtra - 400003, India.',
        )
        booking = haji.primary_booking
        self.assertEqual(booking.agreement_amount, Decimal('550000.00'))
        self.assertEqual(booking.package_rate_snapshot, Decimal('575000.00'))
        self.assertEqual(booking.pending_amount, Decimal('550000.00'))
        self.assertEqual(booking.payment_status, Booking.STATUS_UNPAID)

    def test_country_pin_validation_and_international_address(self):
        self.client.force_login(self.booking_staff)
        bad_pin = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Bad',
                'surname': 'Pin',
                'contact_number': '9876543210',
                'passport_number': 'B1234567',
                'pan_number': 'BADPI1234N',
                'aadhaar_number': '111122223333',
                'city': 'Mumbai',
                'pin_code': '01234',
                'country': 'India',
                'agent': self.agent.pk,
                'package': self.pkg.pk,
                'package_rate': '575000.00',
                'agreement_amount': '575000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': datetime.date.today().isoformat(),
            },
        )
        self.assertEqual(bad_pin.status_code, 200)
        self.assertIn('pin_code', bad_pin.context['form'].errors)

        # Valid international US ZIP
        ok_us = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Omar',
                'surname': 'Ali',
                'contact_number': '+1 2125550199',
                'passport_number': 'US99887766',
                'pan_number': 'OMARA1234B',
                'aadhaar_number': '222233334444',
                'street_building': '550 Madison Ave',
                'city': 'New York',
                'state': 'NY',
                'pin_code': '10022',
                'country': 'USA',
                'agent': self.agent.pk,
                'package': self.pkg.pk,
                'package_rate': '575000.00',
                'agreement_amount': '575000.00',
                'room_sharing': '2 Sharing (Double)',
                'booking_date': datetime.date.today().isoformat(),
            },
        )
        haji_us = Haji.objects.get(surname='Ali')
        self.assertRedirects(ok_us, reverse('hajis:detail', kwargs={'pk': haji_us.pk}))
        self.assertEqual(haji_us.country, 'USA')

    def test_verification_checklist_and_operations_staff_permissions(self):
        haji = Haji.objects.create(
            full_name='Zainab', surname='Begum', contact_number='9820112299', city='Mumbai', country='India'
        )
        self.assertEqual(haji.aadhaar_linked_status, Haji.VERIFY_PENDING)
        self.assertEqual(haji.pan_linked_status, Haji.VERIFY_PENDING)
        self.assertFalse(haji.is_vaccinated)
        self.assertFalse(haji.welcome_kit_received)

        # Operations staff can update checklist & upload vaccination certificate
        self.client.force_login(self.ops_staff)
        cert = SimpleUploadedFile('vax.pdf', b'%PDF-1.4\nVaxCert', content_type='application/pdf')
        resp = self.client.post(
            reverse('hajis:checklist_update', kwargs={'pk': haji.pk}),
            {
                'aadhaar_linked_status': 'YES',
                'pan_linked_status': 'NO',
                'is_vaccinated': 'on',
                'vaccination_date': '2026-10-15',
                'vaccination_remarks': 'Meningococcal ACYW135 completed',
                'vaccination_certificate': cert,
                'welcome_kit_received': 'on',
                'welcome_kit_date': '2026-11-01',
                'welcome_kit_handed_by': 'Tariq Ops',
                'welcome_kit_remarks': 'Bag, Ihram, ID card handed over',
            },
        )
        self.assertRedirects(resp, reverse('hajis:detail', kwargs={'pk': haji.pk}))
        haji.refresh_from_db()
        self.assertEqual(haji.aadhaar_linked_status, 'YES')
        self.assertEqual(haji.pan_linked_status, 'NO')
        self.assertTrue(haji.is_vaccinated)
        self.assertTrue(haji.welcome_kit_received)
        self.assertEqual(haji.welcome_kit_handed_by, 'Tariq Ops')
        self.assertTrue(haji.documents.filter(document_type=HajiDocument.TYPE_VACCINATION).exists())

        # Accounts staff cannot update checklist (403)
        self.client.force_login(self.accounts_staff)
        self.assertEqual(
            self.client.post(reverse('hajis:checklist_update', kwargs={'pk': haji.pk}), {}).status_code,
            403,
        )

    def test_updating_package_rate_preserves_existing_booking_snapshot(self):
        haji = Haji.objects.create(
            full_name='Yusuf', surname='Patel', contact_number='9820011223', city='Surat', country='India'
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
            full_name='Amina', surname='Shaikh', contact_number='9820099887', city='Pune', country='India'
        )
        self.client.force_login(self.accounts_staff)
        self.assertEqual(self.client.get(reverse('hajis:create')).status_code, 403)
        self.assertEqual(self.client.get(reverse('hajis:edit', kwargs={'pk': haji.pk})).status_code, 403)

    def test_soft_delete_rbac_and_dashboard_exclusion(self):
        haji = Haji.objects.create(
            full_name='Ibrahim', surname='Qureshi', contact_number='9820044556', city='Thane', country='India'
        )
        Booking.objects.create(
            haji=haji,
            package=self.pkg,
            package_name_snapshot=self.pkg.name,
            package_rate_snapshot=self.pkg.standard_rate,
            agreement_amount=Decimal('575000.00'),
        )

        self.client.force_login(self.booking_staff)
        self.assertEqual(self.client.post(reverse('hajis:delete', kwargs={'pk': haji.pk})).status_code, 403)

        self.client.force_login(self.manager)
        resp = self.client.post(reverse('hajis:delete', kwargs={'pk': haji.pk}))
        self.assertRedirects(resp, reverse('hajis:list'))
        self.assertEqual(Haji.objects.count(), 0)
        self.assertEqual(Haji.all_objects.count(), 1)

        dash_resp = self.client.get(reverse('dashboard'))
        self.assertEqual(dash_resp.context['total_registered_hajis'], 0)
        self.assertEqual(dash_resp.context['total_booking_amount'], Decimal('0.00'))

    def test_dashboard_alerts_filters_and_directory_exports(self):
        today = datetime.date.today()
        h_expired = Haji.objects.create(
            full_name='Expired', surname='User', contact_number='9811111111', city='Pune', country='India',
            passport_number='E1111111', passport_expiry_date=today - datetime.timedelta(days=5),
            departure_place='Mumbai (BOM)', arrival_place='Jeddah (JED)',
            tentative_departure_date=today + datetime.timedelta(days=15),
        )
        h_3m = Haji.objects.create(
            full_name='Soon3M', surname='User', contact_number='9822222222', city='Surat', country='India',
            passport_number='T2222222', passport_expiry_date=today + datetime.timedelta(days=45),
            departure_place='Ahmedabad (AMD)', arrival_place='Madinah (MED)',
            tentative_arrival_date=today + datetime.timedelta(days=20),
        )

        self.client.force_login(self.manager)
        dash = self.client.get(reverse('dashboard'))
        alerts = dash.context['alerts']
        self.assertEqual(alerts['expired_passports'], 1)
        self.assertEqual(alerts['expiring_3m'], 1)
        self.assertEqual(alerts['upcoming_departures'], 1)
        self.assertEqual(alerts['upcoming_arrivals'], 1)

        resp_exp = self.client.get(reverse('hajis:list'), {'passport_status': 'EXPIRED'})
        self.assertEqual(list(resp_exp.context['page_obj']), [h_expired])

        resp_dep = self.client.get(reverse('hajis:list'), {'departure_place': 'Ahmedabad'})
        self.assertEqual(list(resp_dep.context['page_obj']), [h_3m])

        excel_resp = self.client.get(reverse('hajis:export_excel'))
        self.assertEqual(excel_resp.status_code, 200)
        self.assertTrue(excel_resp.content.startswith(b'PK'))

        pdf_resp = self.client.get(reverse('hajis:export_pdf'))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b'%PDF-'))

        profile_pdf = self.client.get(reverse('hajis:profile_pdf', kwargs={'pk': h_expired.pk}))
        self.assertEqual(profile_pdf.status_code, 200)
        self.assertTrue(profile_pdf.content.startswith(b'%PDF-'))

    def _valid_haji_payload(self, **overrides):
        data = {
            'full_name': 'Saeed',
            'surname': 'Qureshi',
            'contact_number': '+91 9820055501',
            'city': 'Mumbai',
            'country': 'India',
            'passport_number': 'S7654321',
            'pan_number': 'ABCDE5555F',
            'aadhaar_number': '555566667777',
            'agent': self.agent.pk,
            'package': self.pkg.pk,
            'package_rate': '575000.00',
            'agreement_amount': '550000.00',
            'room_sharing': '4 Sharing (Quad)',
            'booking_date': datetime.date.today().isoformat(),
        }
        data.update(overrides)
        return data

    def test_unique_fields_normalization_and_exact_error_messages(self):
        self.client.force_login(self.booking_staff)
        # First valid Haji registration
        ok_resp = self.client.post(reverse('hajis:create'), self._valid_haji_payload())
        haji = Haji.objects.get(surname='Qureshi')
        self.assertRedirects(ok_resp, reverse('hajis:detail', kwargs={'pk': haji.pk}))

        # Verify Aadhaar encryption + masking (never stored raw in aadhaar_number column)
        self.assertEqual(haji.aadhaar_number, 'XXXXXXXX7777')
        self.assertEqual(haji.aadhaar_last4, '7777')
        self.assertEqual(haji.decrypted_aadhaar, '555566667777')
        self.assertTrue(bool(haji.aadhaar_hash))
        self.assertTrue(bool(haji.pan_hash))
        self.assertTrue(bool(haji.passport_hash))

        # 1. Duplicate Contact across spacing / prefix / leading zero variants
        dup_contact = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(
                full_name='PreserveMe',
                contact_number='098200-55501',
                passport_number='M1111111',
                pan_number='XYZAB1234C',
                aadhaar_number='888877776666',
            ),
        )
        self.assertEqual(dup_contact.status_code, 200)
        self.assertIn(DUPLICATE_CONTACT_MSG, dup_contact.context['form'].errors['contact_number'])
        self.assertEqual(dup_contact.context['form'].data['full_name'], 'PreserveMe')

        # 2. Duplicate PAN (case/whitespace normalized)
        dup_pan = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(
                contact_number='+91 9820055502',
                passport_number='M1111112',
                pan_number='abcde 5555 f',
                aadhaar_number='888877776665',
            ),
        )
        self.assertEqual(dup_pan.status_code, 200)
        self.assertIn(DUPLICATE_PAN_MSG, dup_pan.context['form'].errors['pan_number'])

        # 3. Duplicate Aadhaar (with dashes/spaces)
        dup_aadhaar = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(
                contact_number='+91 9820055503',
                passport_number='M1111113',
                pan_number='XYZAB1234D',
                aadhaar_number='5555-6666-7777',
            ),
        )
        self.assertEqual(dup_aadhaar.status_code, 200)
        self.assertIn(DUPLICATE_AADHAAR_MSG, dup_aadhaar.context['form'].errors['aadhaar_number'])

        # 4. Duplicate Passport (case/whitespace variant)
        dup_passport = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(
                contact_number='+91 9820055504',
                passport_number='s 7654321',
                pan_number='XYZAB1234E',
                aadhaar_number='888877776664',
            ),
        )
        self.assertEqual(dup_passport.status_code, 200)
        self.assertIn(DUPLICATE_PASSPORT_MSG, dup_passport.context['form'].errors['passport_number'])

        # 5. Registration without Agent, PAN, and Aadhaar succeeds (all three are optional); missing Contact fails
        optional_res = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(
                agent='',
                contact_number='+91 9820055505',
                passport_number='M1111115',
                pan_number='',
                aadhaar_number='',
            ),
        )
        self.assertEqual(optional_res.status_code, 302)
        self.assertIsNone(Haji.objects.get(passport_number='M1111115').assigned_agent)

        missing_contact = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(
                contact_number='',
                passport_number='M1111116',
            ),
        )
        self.assertEqual(missing_contact.status_code, 200)
        self.assertIn('contact_number', missing_contact.context['form'].errors)

    def test_edit_haji_allows_own_values_reassignment_audit_and_redaction(self):
        self.client.force_login(self.booking_staff)
        self.client.post(reverse('hajis:create'), self._valid_haji_payload())
        haji = Haji.objects.get(surname='Qureshi')
        second_agent = Agent.objects.create(name='Zaid Desk Agent', contact_number='+91 9820099911')

        # Edit same Haji keeping own Contact, PAN, Aadhaar, Passport while changing Agent
        edit_resp = self.client.post(
            reverse('hajis:edit', kwargs={'pk': haji.pk}),
            self._valid_haji_payload(
                full_name='Saeed Updated',
                agent=second_agent.pk,
                aadhaar_number='555566667777',
            ),
        )
        self.assertRedirects(edit_resp, reverse('hajis:detail', kwargs={'pk': haji.pk}))
        haji.refresh_from_db()
        self.assertEqual(haji.full_name, 'Saeed Updated')
        self.assertEqual(haji.assigned_agent.pk, second_agent.pk)

        # Verify AuditLog tracks agent reassignment and redacts sensitive Aadhaar/PAN/Passport
        latest_log = AuditLog.objects.filter(model_name='Haji', object_id=str(haji.pk), action='UPDATE').latest('id')
        self.assertIn('agent', latest_log.changes)
        self.assertEqual(latest_log.changes['agent']['to'], str(second_agent))
        serialized_log = str(latest_log.changes)
        self.assertNotIn('555566667777', serialized_log)
        self.assertNotIn('ABCDE5555F', serialized_log)
        self.assertNotIn('S7654321', serialized_log)

    def test_ajax_unique_validation_endpoint_and_cross_tenant_independence(self):
        self.client.force_login(self.booking_staff)
        self.client.post(reverse('hajis:create'), self._valid_haji_payload())
        haji = Haji.objects.get(surname='Qureshi')

        url = reverse('hajis:validate_unique_ajax')
        # Duplicate rejected
        res_dup = self.client.post(
            url,
            data='{"field":"pan_number","value":"abcde 5555 f","country":"India"}',
            content_type='application/json',
        )
        self.assertEqual(res_dup.status_code, 200)
        self.assertFalse(res_dup.json()['valid'])
        self.assertEqual(res_dup.json()['message'], DUPLICATE_PAN_MSG)

        # Editing own record passes check
        res_own = self.client.post(
            url,
            data=f'{{"field":"pan_number","value":"ABCDE5555F","country":"India","haji_id":{haji.pk}}}',
            content_type='application/json',
        )
        self.assertEqual(res_own.status_code, 200)
        self.assertTrue(res_own.json()['valid'])

        # Tenant B can register the exact same Contact/PAN/Aadhaar/Passport independently
        comp2 = TenantProvisioningService.provision_company(
            name='Noor Umrah Services',
            short_name='Noor Umrah',
            slug='noor_umrah',
            subdomain='noor',
            official_email='noor@test.local',
            country='India',
            plan=self.plan,
            admin_username='noor_admin',
            admin_password='NoorPassword123!',
        )
        with use_tenant(comp2):
            ag2 = Agent.objects.create(name='Noor Agent', contact_number='+91 9810011223')
            pkg2 = Package.objects.create(
                name='Standard', category=Package.CATEGORY_ECONOMY, duration='20 Days', standard_rate=Decimal('300000.00')
            )
            admin2 = CustomUser.objects.get(username='noor_admin')

        self.client.defaults['HTTP_HOST'] = 'noor.localhost'
        self.client.force_login(admin2)
        resp2 = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(agent=ag2.pk, package=pkg2.pk, agreement_amount='300000.00', package_rate='300000.00'),
        )
        with use_tenant(comp2):
            haji2 = Haji.objects.get(surname='Qureshi')
            self.assertEqual(haji2.pan_number, 'ABCDE5555F')
            self.assertRedirects(resp2, reverse('hajis:detail', kwargs={'pk': haji2.pk}))

    def test_old_and_new_indian_passport_formats_across_registration_edit_settings_import_and_ocr(self):
        """Both Old (V2792612) and New (VA792612) formats work across Registration, Edit, Admin Settings, Bulk Import, and OCR."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from accounts.models import CompanySettings
        from bulk_imports.models import BulkImportBatch
        from documents.ocr.parsers import extract_passport_front
        from documents.ocr.providers import OCRLine

        self.client.force_login(self.booking_staff)

        # 1. Registration with Old format (lowercase + spaces -> normalized uppercase) & New format (lowercase -> normalized uppercase)
        r_old = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(
                full_name='OldFormat Haji',
                contact_number='+91 9820010001',
                passport_number=' v 2792612 ',
                pan_number='',
                aadhaar_number='',
            ),
        )
        h_old = Haji.objects.get(passport_number='V2792612')
        self.assertRedirects(r_old, reverse('hajis:detail', kwargs={'pk': h_old.pk}))

        r_new = self.client.post(
            reverse('hajis:create'),
            self._valid_haji_payload(
                full_name='NewFormat Haji',
                contact_number='+91 9820010002',
                passport_number='va792612',
                pan_number='',
                aadhaar_number='',
            ),
        )
        h_new = Haji.objects.get(passport_number='VA792612')
        self.assertRedirects(r_new, reverse('hajis:detail', kwargs={'pk': h_new.pk}))

        # 2. Editing retains own passport number without duplicate error
        edit_own = self.client.post(
            reverse('hajis:edit', kwargs={'pk': h_new.pk}),
            self._valid_haji_payload(
                full_name='NewFormat Edited',
                contact_number='+91 9820010002',
                passport_number=' VA792612 ',
                pan_number='',
                aadhaar_number='',
            ),
        )
        self.assertRedirects(edit_own, reverse('hajis:detail', kwargs={'pk': h_new.pk}))
        h_new.refresh_from_db()
        self.assertEqual(h_new.full_name, 'NewFormat Edited')

        # 3. AJAX endpoint accepts both V2792612 (unused test variation V2792613) and VA792613, rejects invalid format
        ajax_url = reverse('hajis:validate_unique_ajax')
        self.assertTrue(
            self.client.post(
                ajax_url,
                data='{"field":"passport_number","value":"v2792613","country":"India"}',
                content_type='application/json',
            ).json()['valid']
        )
        self.assertTrue(
            self.client.post(
                ajax_url,
                data='{"field":"passport_number","value":"va792613","country":"India"}',
                content_type='application/json',
            ).json()['valid']
        )
        self.assertFalse(
            self.client.post(
                ajax_url,
                data='{"field":"passport_number","value":"123","country":"India"}',
                content_type='application/json',
            ).json()['valid']
        )

        # 4. OCR extraction extracts both Old (V2792612) and New (va 792612 -> VA792612)
        f_old, _, _ = extract_passport_front([OCRLine(text='Passport No: V2792612', confidence=0.95)])
        f_new, _, _ = extract_passport_front([OCRLine(text='Passport No: va 792612', confidence=0.95)])
        self.assertEqual(f_old.get('passport_number'), 'V2792612')
        self.assertEqual(f_new.get('passport_number'), 'VA792612')

        # 5. Bulk CSV Import accepts both V2792619 (Old) and VA792619 (New)
        with override_settings(BULK_IMPORT_SYNC=True):
            csv_bytes = (
                'Full Name,Mobile,Passport No,Package\n'
                'Import Old,9820010011,v2792619,Deluxe Long Package\n'
                'Import New,9820010012,va792619,Deluxe Long Package\n'
            ).encode('utf-8')
            up = self.client.post(
                reverse('bulk_imports:upload'),
                {'import_file': SimpleUploadedFile('passports.csv', csv_bytes)},
            )
            self.assertEqual(up.status_code, 302)
            batch = BulkImportBatch.objects.order_by('-id').first()
            self.assertEqual(batch.ready_count, 2)
            self.client.post(
                reverse('bulk_imports:preview', args=[batch.pk]),
                {'action': 'confirm_import', 'confirm_checkbox': '1'},
            )
            self.assertTrue(Haji.objects.filter(passport_number='V2792619').exists())
            self.assertTrue(Haji.objects.filter(passport_number='VA792619').exists())

        # 6. Admin Settings toggles control format enforcement cleanly while preserving existing rows
        cfg = CompanySettings.get_solo()
        cfg.passport_allow_old_format = False
        cfg.passport_allow_new_format = True
        cfg.save()
        bad_old = self.client.post(
            ajax_url,
            data='{"field":"passport_number","value":"V2792699","country":"India"}',
            content_type='application/json',
        ).json()
        self.assertFalse(bad_old['valid'])
        self.assertIn('New', bad_old['message'])

        # Custom pattern works & strict=False relaxes Indian format validation
        cfg.passport_custom_patterns = r'^IND[0-9]{5}$'
        cfg.save()
        self.assertTrue(
            self.client.post(
                ajax_url,
                data='{"field":"passport_number","value":"ind12345","country":"India"}',
                content_type='application/json',
            ).json()['valid']
        )
        cfg.passport_strict_validation = False
        cfg.save()
        self.assertTrue(
            self.client.post(
                ajax_url,
                data='{"field":"passport_number","value":"V2792699","country":"India"}',
                content_type='application/json',
            ).json()['valid']
        )

