"""Tests for Document security, real RapidOCR/OpenCV/PyMuPDF extraction, MRZ/PAN/Aadhaar parsers, verification, duplicates, and tenant isolation."""
import datetime
import io
import json
import time
from decimal import Decimal
import pymupdf
from PIL import Image, ImageDraw, ImageFont
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from accounts.models import CustomUser
from agents.models import Agent
from documents.models import DocumentExtraction, HajiDocument
from documents.ocr.mrz import _icao_check_digit
from documents.validators import validate_uploaded_file
from hajis.models import Haji, HajiRegistrationDraft
from packages.models import Package
from platform_core.tenant_provisioning import TenantProvisioningService
from tenant_core.state import use_tenant
from tenant_core.test_utils import MultiTenantTestCase


def _load_font(size=26):
    for candidate in (
        'C:/Windows/Fonts/consola.ttf',
        'C:/Windows/Fonts/arial.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf',
    ):
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _render_lines_to_png_bytes(lines, width=1200, line_height=42, font_size=26):
    font = _load_font(font_size)
    height = max(260, 60 + len(lines) * line_height)
    img = Image.new('RGB', (width, height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 30
    for txt in lines:
        draw.text((35, y), txt, fill=(10, 10, 10), font=font)
        y += line_height
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def _render_lines_to_pdf_bytes(lines):
    png_bytes = _render_lines_to_png_bytes(lines)
    doc = pymupdf.open()
    page = doc.new_page(width=800, height=500)
    page.insert_image(pymupdf.Rect(20, 20, 780, 460), stream=png_bytes)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _build_td3_mrz_lines(surname, given, pp_num, nat, dob_yymmdd, sex, exp_yymmdd):
    l1 = f'P<{nat}{surname}<<{given}'.upper().ljust(44, '<')[:44]
    pp_9 = pp_num.upper().ljust(9, '<')[:9]
    c1 = _icao_check_digit(pp_9)
    c2 = _icao_check_digit(dob_yymmdd)
    c3 = _icao_check_digit(exp_yymmdd)
    pers = '<' * 14
    c4 = _icao_check_digit(pers)
    composite = pp_9 + str(c1) + dob_yymmdd + str(c2) + exp_yymmdd + str(c3) + pers + str(c4)
    c5 = _icao_check_digit(composite)
    l2 = f'{pp_9}{c1}{nat}{dob_yymmdd}{c2}{sex}{exp_yymmdd}{c3}{pers}{c4}{c5}'[:44]
    return l1, l2


class DocumentSecurityAndOCRTests(MultiTenantTestCase):
    def setUp(self):
        super().setUp()
        self.booking_staff = CustomUser.objects.create_user(
            username='booker', password='Password123!', role=CustomUser.ROLE_BOOKING_STAFF
        )
        self.accounts_staff = CustomUser.objects.create_user(
            username='acct', password='Password123!', role=CustomUser.ROLE_ACCOUNTS_STAFF
        )
        self.pkg = Package.objects.create(
            name='Deluxe OCR Pkg',
            category=Package.CATEGORY_DELUXE,
            duration='30 Days',
            standard_rate=Decimal('450000.00'),
        )
        self.agent = Agent.objects.create(
            name='Imran Partner',
            contact_number='+91 9820012345',
        )
        self.haji = Haji.objects.create(
            full_name='Salman',
            surname='Mirza',
            contact_number='9820556677',
            city='Mumbai',
            country='India',
            passport_number='A1122334',
        )

    def test_spoofed_pdf_and_exe_rejected_by_validator(self):
        fake_pdf = SimpleUploadedFile('evil.pdf', b'MZ_THIS_IS_NOT_A_PDF', content_type='application/pdf')
        with self.assertRaises(ValidationError):
            validate_uploaded_file(fake_pdf)

        exe_file = SimpleUploadedFile('malware.exe', b'MZ1234', content_type='application/octet-stream')
        with self.assertRaises(ValidationError):
            validate_uploaded_file(exe_file)

        valid_pdf = SimpleUploadedFile('passport.pdf', b'%PDF-1.4\n%ValidHeader\n', content_type='application/pdf')
        self.assertEqual(validate_uploaded_file(valid_pdf), 'application/pdf')

    def test_accounts_staff_blocked_from_passport_and_aadhaar_documents_and_ocr_upload(self):
        passport_doc = HajiDocument.objects.create(
            haji=self.haji,
            document_type=HajiDocument.TYPE_PASSPORT_FRONT,
            file=SimpleUploadedFile('pp.pdf', b'%PDF-1.4\nPassport', content_type='application/pdf'),
            original_filename='pp.pdf',
            mime_type='application/pdf',
            file_size=18,
            uploaded_by=self.booking_staff,
        )
        receipt_doc = HajiDocument.objects.create(
            haji=self.haji,
            document_type=HajiDocument.TYPE_PAYMENT_RECEIPT,
            file=SimpleUploadedFile('rcpt.pdf', b'%PDF-1.4\nReceipt', content_type='application/pdf'),
            original_filename='rcpt.pdf',
            mime_type='application/pdf',
            file_size=17,
            uploaded_by=self.accounts_staff,
        )

        self.client.force_login(self.accounts_staff)
        self.assertEqual(
            self.client.get(reverse('documents:serve_document', kwargs={'doc_id': passport_doc.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse('documents:ocr_upload'), {'document_type': 'PAN_CARD'}).status_code,
            403,
        )
        resp_rcpt = self.client.get(reverse('documents:serve_document', kwargs={'doc_id': receipt_doc.pk}))
        self.assertEqual(resp_rcpt.status_code, 200)
        resp_rcpt.close()

        self.client.force_login(self.booking_staff)
        resp_pp = self.client.get(reverse('documents:serve_document', kwargs={'doc_id': passport_doc.pk}))
        self.assertEqual(resp_pp.status_code, 200)
        resp_pp.close()

    @override_settings(OCR_ASYNC_ENABLED=False)
    def test_real_ocr_passport_front_back_pan_aadhaar_and_registration_workflow(self):
        self.client.force_login(self.booking_staff)
        draft_key = 'drafttestkey001'
        ocr_url = reverse('documents:ocr_upload')

        # 1. Upload Passport Front PNG with real MRZ + VIZ text
        mrz1, mrz2 = _build_td3_mrz_lines('ANSARI', 'IMRAN<ALI', 'Z8877665', 'IND', '880514', 'M', '320820')
        pp_front_png = _render_lines_to_png_bytes([
            'REPUBLIC OF INDIA PASSPORT',
            'Surname: ANSARI',
            'Given Name: IMRAN ALI',
            'Nationality: INDIAN',
            'Date of Birth: 14/05/1988',
            'Place of Birth: MUMBAI',
            'Place of Issue: MUMBAI',
            'Date of Issue: 21/08/2022',
            'Date of Expiry: 20/08/2032',
            mrz1,
            mrz2,
        ])
        res_pp = self.client.post(
            ocr_url,
            {
                'document_type': 'PASSPORT_FRONT',
                'draft_key': draft_key,
                'sync': '1',
                'file': SimpleUploadedFile('passport_front.png', pp_front_png, content_type='image/png'),
            },
        )
        self.assertEqual(res_pp.status_code, 200)
        pp_data = res_pp.json()
        self.assertTrue(pp_data['ok'])
        self.assertEqual(pp_data['ocr_status'], HajiDocument.OCR_NEEDS_REVIEW)
        pp_fields = pp_data['extraction']['fields']
        self.assertEqual(pp_fields.get('passport_number'), 'Z8877665')
        self.assertEqual(pp_fields.get('date_of_birth'), '1988-05-14')
        self.assertEqual(pp_fields.get('passport_expiry_date'), '2032-08-20')
        self.assertEqual(pp_fields.get('gender'), 'Male')
        self.assertEqual(pp_fields.get('nationality'), 'India')

        # 2. Upload Passport Back Page (Parent name, no address case)
        pp_back_png = _render_lines_to_png_bytes([
            'Name of Father: HASSAN ANSARI',
            'Name of Mother: ZAINAB ANSARI',
            'File No: BO2064512345622',
        ])
        res_ppb = self.client.post(
            ocr_url,
            {
                'document_type': 'PASSPORT_BACK',
                'draft_key': draft_key,
                'sync': '1',
                'file': SimpleUploadedFile('passport_back.png', pp_back_png, content_type='image/png'),
            },
        )
        ppb_data = res_ppb.json()
        self.assertEqual(ppb_data['extraction']['fields'].get('father_name'), 'Hassan Ansari')

        # 3. Upload PAN Card PDF (rendered via PyMuPDF + RapidOCR!)
        pan_pdf = _render_lines_to_pdf_bytes([
            'INCOME TAX DEPARTMENT',
            'GOVT. OF INDIA',
            'Permanent Account Number Card',
            'ANSIA8899K',
            'Name: IMRAN ALI ANSARI',
            "Father's Name: HASSAN ANSARI",
            'Date of Birth: 14/05/1988',
        ])
        res_pan = self.client.post(
            ocr_url,
            {
                'document_type': 'PAN_CARD',
                'draft_key': draft_key,
                'sync': '1',
                'file': SimpleUploadedFile('pan.pdf', pan_pdf, content_type='application/pdf'),
            },
        )
        pan_data = res_pan.json()
        self.assertEqual(pan_data['extraction']['fields'].get('pan_number'), 'ANSIA8899K')

        # 4. Upload Aadhaar Front + Aadhaar Back
        aadhaar_front_png = _render_lines_to_png_bytes([
            'GOVERNMENT OF INDIA',
            'IMRAN ALI ANSARI',
            'DOB: 14/05/1988',
            'MALE',
            '4567 8901 2345',
        ])
        res_af = self.client.post(
            ocr_url,
            {
                'document_type': 'AADHAAR_FRONT',
                'draft_key': draft_key,
                'sync': '1',
                'file': SimpleUploadedFile('aadhaar_front.png', aadhaar_front_png, content_type='image/png'),
            },
        )
        af_data = res_af.json()
        self.assertEqual(af_data['extraction']['fields'].get('aadhaar_number'), '456789012345')
        self.assertEqual(af_data['extraction']['fields'].get('gender'), 'Male')
        # DB JSON must store masked Aadhaar, never plaintext
        ext_db = DocumentExtraction.objects.get(pk=af_data['extraction']['id'])
        self.assertEqual(ext_db.extracted_data.get('aadhaar_number'), 'XXXXXXXX2345')

        aadhaar_back_png = _render_lines_to_png_bytes([
            'UNIQUE IDENTIFICATION AUTHORITY OF INDIA',
            'Address: 45, 2nd Floor, Al Ezz Arcade,',
            'Bhendi Bazar, Mumbai, Maharashtra - 400003',
            'India',
        ])
        res_ab = self.client.post(
            ocr_url,
            {
                'document_type': 'AADHAAR_BACK',
                'draft_key': draft_key,
                'sync': '1',
                'file': SimpleUploadedFile('aadhaar_back.png', aadhaar_back_png, content_type='image/png'),
            },
        )
        ab_data = res_ab.json()
        ab_fields = ab_data['extraction']['fields']
        self.assertEqual(ab_fields.get('pin_code'), '400003')
        self.assertEqual(ab_fields.get('state'), 'Maharashtra')
        self.assertEqual(ab_fields.get('country'), 'India')
        self.assertTrue(bool(ab_data['extraction']['full_extracted_address']))

        # 5. Save Draft & resume draft on Add New Haji page
        save_draft_res = self.client.post(
            reverse('hajis:save_draft_ajax'),
            data=json.dumps({
                'draft_key': draft_key,
                'form_data': {'full_name': 'Imran Ali', 'surname': 'Ansari', 'passport_number': 'Z8877665'},
                'verification_state': {'passport_number': {'status': 'AMBER'}},
            }),
            content_type='application/json',
        )
        self.assertTrue(save_draft_res.json()['ok'])
        resume_res = self.client.get(reverse('hajis:create'), {'draft': draft_key})
        self.assertEqual(resume_res.status_code, 200)

        # 6. Submitting without confirming AMBER critical OCR fields is blocked until confirmed
        unconfirmed_post = self.client.post(
            reverse('hajis:create'),
            {
                'draft_key': draft_key,
                'ocr_verification_json': json.dumps({'passport_number': {'status': 'AMBER'}}),
                'full_name': 'Imran Ali',
                'given_name': 'Imran Ali',
                'surname': 'Ansari',
                'date_of_birth': '1988-05-14',
                'gender': 'Male',
                'nationality': 'India',
                'father_name': 'Hassan Ansari',
                'contact_number': '+91 9820088776',
                'house_number': '45',
                'floor_number': '2nd Floor',
                'street_building': 'Al Ezz Arcade',
                'area_locality': 'Bhendi Bazar',
                'city': 'Mumbai',
                'state': 'Maharashtra',
                'pin_code': '400003',
                'country': 'India',
                'passport_number': 'Z8877665',
                'passport_issue_date': '2022-08-21',
                'passport_issue_place': 'Mumbai',
                'passport_expiry_date': '2032-08-20',
                'pan_number': 'ANSIA8899K',
                'aadhaar_number': '456789012345',
                'agent': self.agent.pk,
                'package': self.pkg.pk,
                'package_rate': '450000.00',
                'agreement_amount': '440000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': datetime.date.today().isoformat(),
            },
        )
        self.assertEqual(unconfirmed_post.status_code, 200)
        self.assertIn('confirm_ocr_identity', unconfirmed_post.context['form'].errors)

        # 7. Retry OCR preserves verified extraction history
        self.client.post(reverse('documents:ocr_verify', kwargs={'doc_id': pp_data['doc_id']}))
        self.client.post(reverse('documents:ocr_retry', kwargs={'doc_id': pp_data['doc_id']}), {'sync': '1'})
        self.assertEqual(
            DocumentExtraction.objects.filter(document_id=pp_data['doc_id']).count(),
            2,
        )
        self.assertTrue(
            DocumentExtraction.objects.filter(
                document_id=pp_data['doc_id'],
                verification_status=DocumentExtraction.VERIFY_VERIFIED,
            ).exists()
        )

        # 8. Confirm critical fields & submit registration -> attaches all 5 OCR docs & removes draft
        ok_post = self.client.post(
            reverse('hajis:create'),
            {
                'draft_key': draft_key,
                'ocr_verification_json': json.dumps({'passport_number': {'status': 'AMBER'}}),
                'confirm_ocr_identity': 'on',
                'full_name': 'Imran Ali',
                'given_name': 'Imran Ali',
                'surname': 'Ansari',
                'date_of_birth': '1988-05-14',
                'gender': 'Male',
                'nationality': 'India',
                'father_name': 'Hassan Ansari',
                'contact_number': '+91 9820088776',
                'house_number': '45',
                'floor_number': '2nd Floor',
                'street_building': 'Al Ezz Arcade',
                'area_locality': 'Bhendi Bazar',
                'city': 'Mumbai',
                'state': 'Maharashtra',
                'pin_code': '400003',
                'country': 'India',
                'passport_number': 'Z8877665',
                'passport_issue_date': '2022-08-21',
                'passport_issue_place': 'Mumbai',
                'passport_expiry_date': '2032-08-20',
                'pan_number': 'ANSIA8899K',
                'aadhaar_number': '456789012345',
                'agent': self.agent.pk,
                'package': self.pkg.pk,
                'package_rate': '450000.00',
                'agreement_amount': '440000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': datetime.date.today().isoformat(),
            },
        )
        saved_haji = Haji.objects.get(passport_number='Z8877665')
        self.assertRedirects(ok_post, reverse('hajis:detail', kwargs={'pk': saved_haji.pk}))
        self.assertEqual(saved_haji.documents.count(), 5)
        self.assertFalse(HajiRegistrationDraft.objects.filter(draft_key=draft_key).exists())

        # 9. Duplicate Passport/PAN/Aadhaar detected by OCR on a new upload
        dup_pan_res = self.client.post(
            ocr_url,
            {
                'document_type': 'PAN_CARD',
                'draft_key': 'newdraftkey002',
                'sync': '1',
                'file': SimpleUploadedFile('pan_dup.pdf', pan_pdf, content_type='application/pdf'),
            },
        )
        self.assertIn('pan_number', dup_pan_res.json()['duplicate_warnings'])

    def test_ocr_failure_preserves_file_and_allows_manual_registration_plus_tenant_isolation(self):
        self.client.force_login(self.booking_staff)
        # Blank white image -> OCR finds no text -> FAILED gracefully, document preserved
        blank_img = Image.new('RGB', (400, 200), color=(255, 255, 255))
        buf = io.BytesIO()
        blank_img.save(buf, format='PNG')
        fail_res = self.client.post(
            reverse('documents:ocr_upload'),
            {
                'document_type': 'PASSPORT_FRONT',
                'draft_key': 'blankdraft001',
                'sync': '1',
                'file': SimpleUploadedFile('blank.png', buf.getvalue(), content_type='image/png'),
            },
        )
        self.assertEqual(fail_res.status_code, 200)
        fail_data = fail_res.json()
        self.assertEqual(fail_data['ocr_status'], HajiDocument.OCR_FAILED)
        self.assertTrue(HajiDocument.objects.filter(pk=fail_data['doc_id']).exists())

        # Manual registration still succeeds without OCR extraction
        manual_res = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Manual',
                'surname': 'Entry',
                'contact_number': '+91 9820044411',
                'city': 'Pune',
                'country': 'India',
                'passport_number': 'M4445556',
                'pan_number': 'MANUL1234Z',
                'aadhaar_number': '909080807070',
                'agent': self.agent.pk,
                'package': self.pkg.pk,
                'package_rate': '450000.00',
                'agreement_amount': '450000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': datetime.date.today().isoformat(),
            },
        )
        m_haji = Haji.objects.get(passport_number='M4445556')
        self.assertRedirects(manual_res, reverse('hajis:detail', kwargs={'pk': m_haji.pk}))

        # Cross-tenant isolation: Tenant B cannot access Tenant A's OCR status/files
        comp2 = TenantProvisioningService.provision_company(
            name='Al-Madina Safar',
            short_name='Al-Madina',
            slug='al_madina',
            subdomain='almadina',
            official_email='madina@test.local',
            country='India',
            plan=self.plan,
            admin_username='madina_admin',
            admin_password='MadinaPassword123!',
        )
        with use_tenant(comp2):
            u2 = CustomUser.objects.get(username='madina_admin')
        self.client.defaults['HTTP_HOST'] = 'almadina.localhost'
        self.client.force_login(u2)
        self.assertEqual(
            self.client.get(reverse('documents:ocr_status', kwargs={'doc_id': fail_data['doc_id']})).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('documents:serve_document', kwargs={'doc_id': fail_data['doc_id']})).status_code,
            404,
        )
