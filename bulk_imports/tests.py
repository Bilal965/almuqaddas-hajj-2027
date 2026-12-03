import csv
import datetime
import io
import json
from decimal import Decimal
from unittest.mock import patch

import openpyxl
import xlrd
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from accounts.models import CompanySettings, CustomUser
from agents.models import Agent
from audit.models import AuditLog
from bookings.models import Booking
from bulk_imports.importer import execute_bulk_import_batch
from bulk_imports.models import BulkImportBatch, BulkImportRow
from bulk_imports.schema import auto_map_headers
from hajis.models import Haji
from packages.models import Package
from payments.models import PaymentReceipt, PaymentTransaction
from platform_core.tenant_provisioning import TenantProvisioningService
from subscriptions.models import CompanySubscription
from tenant_core.state import use_tenant
from tenant_core.test_utils import MultiTenantTestCase


def _make_xlsx_bytes(headers, rows, sheet_title='Haji Import Sheet'):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


class BulkHajiImportTests(MultiTenantTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = CustomUser.objects.create_user(
            username='admin_imp',
            email='admin_imp@test.local',
            password='Password@123',
            role=CustomUser.ROLE_COMPANY_ADMIN,
            is_staff=True,
        )
        self.staff_user = CustomUser.objects.create_user(
            username='staff_imp',
            email='staff_imp@test.local',
            password='Password@123',
            role=CustomUser.ROLE_BOOKING_STAFF,
        )
        self.accountant_user = CustomUser.objects.create_user(
            username='acc_imp',
            email='acc_imp@test.local',
            password='Password@123',
            role=CustomUser.ROLE_ACCOUNTS_STAFF,
        )

        self.agent_a = Agent.objects.create(
            name='Imran Travels Agent',
            contact_number='+919820011223',
            agency_name='Mumbai Travels',
            is_active=True,
        )
        self.agent_b = Agent.objects.create(
            name='Safa Coordinator',
            contact_number='+919820044556',
            agency_name='Delhi Travels',
            is_active=True,
        )
        self.pkg_deluxe = Package.objects.create(
            name='Deluxe Hajj 2026',
            category=Package.CATEGORY_DELUXE,
            duration='40 Days',
            standard_rate=Decimal('650000.00'),
            is_active=True,
        )
        self.client.force_login(self.staff_user)

    def _headers(self):
        return [
            'Full Name', 'Surname', 'Gender', 'DOB', 'Mobile', 'Passport No',
            'Passport Holder Name', 'Mother Name', 'Passport Issue Date', 'Passport Expiry Date',
            'PAN Number', 'PAN Father Name', 'Aadhaar Number', 'Aadhaar Address',
            'House No', 'City', 'State', 'PIN Code',
            'Agent', 'Agent Contact', 'Package', 'Agreement Amount',
            'Advance Amount', 'Payment Mode', 'Payment Reference',
            'Departure', 'Arrival', 'Departure Date', 'Arrival Date',
            'Passport Front Ref',
        ]

    def test_permissions_and_sidebar_visibility(self):
        # Staff can open upload and history pages and see sidebar items
        resp = self.client.get(reverse('bulk_imports:upload'), HTTP_HOST=self.tenant_host)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Bulk Import Hajis')
        self.assertContains(resp, 'Import History')

        # Accountant is strictly blocked (403)
        self.client.force_login(self.accountant_user)
        for url_name in ('bulk_imports:upload', 'bulk_imports:history', 'bulk_imports:template_xlsx'):
            r = self.client.get(reverse(url_name), HTTP_HOST=self.tenant_host)
            self.assertEqual(r.status_code, 403)

    def test_sample_templates_download_and_example_row_skipped(self):
        # Sample XLSX template contains organized section sheets + Active Agents & Packages sheet
        xlsx_resp = self.client.get(reverse('bulk_imports:template_xlsx'), HTTP_HOST=self.tenant_host)
        self.assertEqual(xlsx_resp.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
        self.assertIn('Haji Import Sheet', wb.sheetnames)
        self.assertIn('Passport Details', wb.sheetnames)
        self.assertIn('PAN Details', wb.sheetnames)
        self.assertIn('Aadhaar Details', wb.sheetnames)
        self.assertIn('Active Agents & Packages', wb.sheetnames)
        self.assertIn('[EXAMPLE - AUTO SKIPPED]', str(wb['Haji Import Sheet']['A3'].value))

        # Re-uploading sample template alone yields no data rows because [EXAMPLE] row is skipped
        upload_resp = self.client.post(
            reverse('bulk_imports:upload'),
            {'import_file': SimpleUploadedFile('Haji_Bulk_Import_Template.xlsx', xlsx_resp.content)},
            HTTP_HOST=self.tenant_host,
        )
        self.assertEqual(upload_resp.status_code, 200)
        self.assertContains(upload_resp, 'no Haji data rows')

        # Sample CSV template downloads properly
        csv_resp = self.client.get(reverse('bulk_imports:template_csv'), HTTP_HOST=self.tenant_host)
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn('Full Name', csv_resp.content.decode('utf-8-sig'))

    def test_auto_map_does_not_falsely_map_unrelated_columns(self):
        headers = ['Name', 'Mobile', 'Father Note Extra', 'Customer Remarks ID', 'PAN No']
        mapped = auto_map_headers(headers)
        self.assertEqual(mapped['Name'], 'full_name')
        self.assertEqual(mapped['Mobile'], 'contact_number')
        self.assertEqual(mapped['PAN No'], 'pan_number')
        self.assertEqual(mapped['Father Note Extra'], '')
        self.assertEqual(mapped['Customer Remarks ID'], '')

    def test_file_validation_errors_and_max_rows_limit(self):
        # Wrong extension
        r1 = self.client.post(
            reverse('bulk_imports:upload'),
            {'import_file': SimpleUploadedFile('notes.txt', b'hello world')},
            HTTP_HOST=self.tenant_host,
        )
        self.assertContains(r1, 'Unsupported file type')

        # Fake .xlsx (bad magic bytes)
        r2 = self.client.post(
            reverse('bulk_imports:upload'),
            {'import_file': SimpleUploadedFile('fake.xlsx', b'NOT A ZIP FILE')},
            HTTP_HOST=self.tenant_host,
        )
        self.assertContains(r2, 'Invalid .xlsx file format')

        # Configurable max_bulk_import_rows enforcement
        settings_obj = CompanySettings.get_solo()
        settings_obj.max_bulk_import_rows = 2
        settings_obj.save()

        xlsx_bytes = _make_xlsx_bytes(
            ['Full Name', 'Mobile'],
            [['A', '9800000001'], ['B', '9800000002'], ['C', '9800000003']],
        )
        r3 = self.client.post(
            reverse('bulk_imports:upload'),
            {'import_file': SimpleUploadedFile('too_many.xlsx', xlsx_bytes)},
            HTTP_HOST=self.tenant_host,
        )
        self.assertContains(r3, 'exceeds the configured maximum of 2 rows')

    @override_settings(BULK_IMPORT_SYNC=True)
    def test_full_xlsx_validation_duplicates_review_override_and_idempotent_import(self):
        # Existing Haji in current tenant DB to test DB duplicate check
        Haji.objects.create(
            full_name='Existing Tenant Haji',
            contact_number='9811111111',
            passport_number='A1111111',
            pan_number='AAAAA1111A',
            aadhaar_number='111122223333',
            city='Mumbai',
            country='India',
        )

        # Cross-tenant Haji in another DB MUST NOT trigger duplicate inside current tenant!
        other_company = TenantProvisioningService.provision_company(
            name='Other Hajj Co',
            short_name='Other Hajj',
            slug='otherco',
            subdomain='otherco',
            official_email='other@test.local',
            admin_username='otheradmin',
            admin_password='Password@123',
            plan=self.plan,
            subscription_status=CompanySubscription.STATUS_ACTIVE,
        )
        with use_tenant(other_company, other_company.db_config.db_alias):
            Haji.objects.create(
                full_name='Other Tenant Pilgrim',
                contact_number='9822222222',
                passport_number='B2222222',
                pan_number='BBBBB2222B',
                aadhaar_number='444455556666',
                city='Delhi',
                country='India',
            )

        rows = [
            # Row 2: Valid READY row with optional advance payment + extra Passport/PAN/Aadhaar fields
            # Uses same Mobile/PAN/Passport/Aadhaar as Other Tenant -> MUST succeed in this tenant!
            [
                'Ahmed Raza Shaikh', 'Shaikh', 'Male', '1980-05-12', '+919822222222', 'B2222222',
                'AHMED RAZA SHAIKH', 'Zainab Bi', '2022-01-10', '2032-01-09',
                'BBBBB2222B', 'Rashid Shaikh', '444455556666', '45 Nagpada Street Mumbai',
                '45', 'Mumbai', 'Maharashtra', '400008',
                self.agent_a.agent_id, '+919999999999', 'Deluxe Hajj 2026', '650000',
                '150000', 'UPI', 'UTR123456',
                'Mumbai', 'Jeddah', '2026-06-15', '2026-07-25',
                'uploads/ahmed_passport_front.pdf',
            ],
            # Row 3: Duplicate mobile against Existing Tenant Haji
            [
                'Duplicate DB Haji', 'Khan', 'Male', '1982-01-01', '9811111111', 'C3333333',
                '', '', '2022-01-10', '2032-01-09',
                'CCCCC3333C', '', '777788889999', '',
                '', 'Mumbai', 'Maharashtra', '400001',
                self.agent_a.agent_id, '', 'Deluxe Hajj 2026', '650000',
                '', '', '',
                'Mumbai', 'Jeddah', '', '',
                '',
            ],
            # Row 4: Duplicate Aadhaar inside uploaded file (matches Row 2)
            [
                'In-File Dup Haji', 'Ansari', 'Male', '1985-03-04', '9833333333', 'D4444444',
                '', '', '2022-01-10', '2032-01-09',
                'DDDDD4444D', '', '444455556666', '',
                '', 'Delhi', 'Delhi', '110001',
                self.agent_a.agent_id, '', 'Deluxe Hajj 2026', '650000',
                '', '', '',
                'Delhi', 'Jeddah', '', '',
                '',
            ],
            # Row 5: Unknown Package -> flagged NEEDS_REVIEW (not auto-created!)
            [
                'Review Package Haji', 'Syed', 'Female', '1990-08-20', '9844444444', 'E5555555',
                '', '', '2022-01-10', '2032-01-09',
                'EEEEE5555E', '', '999900001111', '',
                '', 'Pune', 'Maharashtra', '411001',
                self.agent_b.agent_id, '', 'Mystery Package XYZ', '500000',
                '', '', '',
                'Mumbai', 'Jeddah', '', '',
                '',
            ],
            # Row 6: Validation error (invalid PAN & missing Aadhaar)
            [
                'Bad Format Haji', 'Mirza', 'Male', '1991-09-10', '9855555555', 'F6666666',
                '', '', '2022-01-10', '2032-01-09',
                'INVALIDPAN', '', '', '',
                '', 'Lucknow', 'UP', '226001',
                self.agent_a.agent_id, '', 'Deluxe Hajj 2026', '600000',
                '', '', '',
                'Lucknow', 'Jeddah', '', '',
                '',
            ],
        ]

        xlsx_bytes = _make_xlsx_bytes(self._headers(), rows)
        upload_resp = self.client.post(
            reverse('bulk_imports:upload'),
            {'import_file': SimpleUploadedFile('hajis_batch.xlsx', xlsx_bytes)},
            HTTP_HOST=self.tenant_host,
        )
        self.assertEqual(upload_resp.status_code, 302)
        batch = BulkImportBatch.objects.get()
        self.assertEqual(batch.total_rows, 5)
        self.assertEqual(batch.ready_count, 1)
        self.assertEqual(batch.duplicate_count, 2)
        self.assertEqual(batch.needs_review_count, 1)
        self.assertEqual(batch.error_count, 1)
        # Ensure unknown package was NEVER auto-created
        self.assertFalse(Package.objects.filter(name='Mystery Package XYZ').exists())

        # Resolve the unknown package manually -> ready_count goes from 1 to 2!
        preview_url = reverse('bulk_imports:preview', args=[batch.pk])
        headers = batch.detected_headers_json
        post_data = {
            'action': 'update_mapping',
            'pkg_override_label_1': 'Mystery Package XYZ',
            'pkg_override_target_1': str(self.pkg_deluxe.pk),
        }
        for i, h in enumerate(headers):
            post_data[f'map_col_{i}'] = batch.column_mapping_json.get(h, '')
        remap_resp = self.client.post(preview_url, post_data, HTTP_HOST=self.tenant_host)
        self.assertEqual(remap_resp.status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.ready_count, 2)
        self.assertEqual(batch.needs_review_count, 0)

        # Preview masks Aadhaar (never leaks raw 12 digits in preview HTML)
        prev_get = self.client.get(preview_url, HTTP_HOST=self.tenant_host)
        self.assertContains(prev_get, 'XXXXXXXX6666')
        self.assertNotContains(prev_get, '444455556666')

        # Error report masks sensitive IDs too
        err_resp = self.client.get(reverse('bulk_imports:error_report', args=[batch.pk]) + '?format=csv', HTTP_HOST=self.tenant_host)
        self.assertEqual(err_resp.status_code, 200)
        err_csv = err_resp.content.decode('utf-8-sig')
        self.assertNotIn('444455556666', err_csv)
        self.assertIn('XXXXXXXX6666', err_csv)

        # Confirm without checkbox must not execute
        no_check_resp = self.client.post(preview_url, {'action': 'confirm_import'}, HTTP_HOST=self.tenant_host)
        self.assertEqual(no_check_resp.status_code, 302)
        self.assertEqual(Haji.objects.filter(full_name='Ahmed Raza Shaikh').count(), 0)

        # Confirm with checkbox executes atomic import
        confirm_resp = self.client.post(
            preview_url,
            {'action': 'confirm_import', 'confirm_checkbox': '1'},
            HTTP_HOST=self.tenant_host,
        )
        self.assertEqual(confirm_resp.status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.imported_count, 2)
        self.assertEqual(batch.skipped_count, 3)
        self.assertEqual(batch.failed_count, 0)

        haji = Haji.objects.get(full_name='Ahmed Raza Shaikh')
        self.assertEqual(haji.mother_name, 'Zainab Bi')
        self.assertEqual(haji.pan_father_name, 'Rashid Shaikh')
        self.assertEqual(haji.passport_front_ref, 'uploads/ahmed_passport_front.pdf')
        # Did NOT overwrite agent DB phone with fake spreadsheet value +919999999999
        self.assertEqual(haji.assigned_agent, self.agent_a)
        self.assertEqual(haji.assigned_agent.contact_number, '+919820011223')

        booking = Booking.objects.get(haji=haji)
        self.assertEqual(booking.total_paid, Decimal('150000.00'))
        self.assertEqual(booking.pending_amount, Decimal('500000.00'))
        self.assertEqual(PaymentTransaction.objects.filter(booking=booking).count(), 1)
        self.assertEqual(PaymentReceipt.objects.filter(transaction__booking=booking).count(), 1)

        # Idempotent retry does not duplicate already imported Hajis
        execute_bulk_import_batch(batch.pk, actor_user_id=self.staff_user.pk)
        self.assertEqual(Haji.objects.filter(full_name='Ahmed Raza Shaikh').count(), 1)
        self.assertEqual(PaymentTransaction.objects.filter(booking=booking).count(), 1)

        # Status JSON & History & AuditLog redaction
        status_json = self.client.get(reverse('bulk_imports:status_api', args=[batch.pk]), HTTP_HOST=self.tenant_host).json()
        self.assertEqual(status_json['imported_count'], 2)
        self.assertTrue(status_json['is_finished'])

        audit = AuditLog.objects.filter(action='BULK_IMPORT', object_id=str(batch.pk)).first()
        self.assertIsNotNone(audit)
        self.assertNotIn('444455556666', json.dumps(audit.changes) + audit.notes)

        hist_resp = self.client.get(reverse('bulk_imports:history'), HTTP_HOST=self.tenant_host)
        self.assertContains(hist_resp, batch.batch_code)

    @override_settings(BULK_IMPORT_SYNC=True)
    def test_csv_import_and_xls_mock_parsing(self):
        # CSV upload end-to-end
        csv_buf = io.StringIO()
        writer = csv.writer(csv_buf)
        writer.writerow(['Name', 'Mobile', 'Passport No', 'PAN', 'Aadhaar', 'Agent', 'Package'])
        writer.writerow(['Zaid CSV Haji', '9866666666', 'G7777777', 'GGGGG7777G', '123412341234', self.agent_a.agent_id, 'Deluxe Hajj 2026'])
        upload_resp = self.client.post(
            reverse('bulk_imports:upload'),
            {'import_file': SimpleUploadedFile('hajis.csv', csv_buf.getvalue().encode('utf-8'))},
            HTTP_HOST=self.tenant_host,
        )
        self.assertEqual(upload_resp.status_code, 302)
        batch = BulkImportBatch.objects.order_by('-id').first()
        self.assertEqual(batch.file_format, 'csv')
        self.assertEqual(batch.ready_count, 1)

        self.client.post(
            reverse('bulk_imports:preview', args=[batch.pk]),
            {'action': 'confirm_import', 'confirm_checkbox': '1'},
            HTTP_HOST=self.tenant_host,
        )
        self.assertTrue(Haji.objects.filter(full_name='Zaid CSV Haji').exists())

        # .xls parsing with real OLE header magic bytes and mocked xlrd workbook
        class _Cell:
            def __init__(self, value, ctype=xlrd.XL_CELL_TEXT):
                self.value = value
                self.ctype = ctype

        class _MockSheet:
            name = 'Sheet1'
            nrows = 2
            ncols = 7
            _data = [
                [_Cell('Name'), _Cell('Mobile'), _Cell('Passport No'), _Cell('PAN'), _Cell('Aadhaar'), _Cell('Agent'), _Cell('Package')],
                [_Cell('Bilal XLS Haji'), _Cell('9877777777'), _Cell('H8888888'), _Cell('HHHHH8888H'), _Cell('987698769876'), _Cell('Safa Coordinator'), _Cell('Deluxe Hajj 2026')],
            ]

            def cell(self, r, c):
                return self._data[r][c]

        class _MockWorkbook:
            nsheets = 1
            datemode = 0

            def sheet_by_index(self, idx):
                return _MockSheet()

        ole_header = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\x00' * 128
        with patch('bulk_imports.parser.xlrd.open_workbook', return_value=_MockWorkbook()):
            xls_resp = self.client.post(
                reverse('bulk_imports:upload'),
                {'import_file': SimpleUploadedFile('legacy.xls', ole_header)},
                HTTP_HOST=self.tenant_host,
            )
        self.assertEqual(xls_resp.status_code, 302)
        xls_batch = BulkImportBatch.objects.order_by('-id').first()
        self.assertEqual(xls_batch.file_format, 'xls')
        self.assertEqual(xls_batch.ready_count, 1)
