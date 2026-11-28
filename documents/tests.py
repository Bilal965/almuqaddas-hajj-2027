"""Document access control and magic-byte file upload validation tests."""
import shutil
import tempfile
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import CustomUser
from documents.models import HajiDocument
from documents.validators import validate_uploaded_file
from hajis.models import Haji


@override_settings(
    STORAGES={
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    }
)
class DocumentSecurityTests(TestCase):
    def setUp(self):
        self.temp_media = tempfile.mkdtemp()
        self.booking_staff = CustomUser.objects.create_user(
            username='booker', password='Password123!', role=CustomUser.ROLE_BOOKING_STAFF
        )
        self.accounts_staff = CustomUser.objects.create_user(
            username='acct', password='Password123!', role=CustomUser.ROLE_ACCOUNTS_STAFF
        )
        self.haji = Haji.objects.create(
            full_name='Salman',
            surname='Mirza',
            contact_number='9820556677',
            full_address='Mumbai',
            passport_number='A1122334',
        )

    def tearDown(self):
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_spoofed_pdf_and_exe_rejected_by_validator(self):
        fake_pdf = SimpleUploadedFile('evil.pdf', b'MZ_THIS_IS_NOT_A_PDF', content_type='application/pdf')
        with self.assertRaises(ValidationError):
            validate_uploaded_file(fake_pdf)

        exe_file = SimpleUploadedFile('malware.exe', b'MZ1234', content_type='application/octet-stream')
        with self.assertRaises(ValidationError):
            validate_uploaded_file(exe_file)

        valid_pdf = SimpleUploadedFile('passport.pdf', b'%PDF-1.4\n%ValidHeader\n', content_type='application/pdf')
        self.assertEqual(validate_uploaded_file(valid_pdf), 'application/pdf')

    def test_accounts_staff_blocked_from_passport_and_aadhaar_documents(self):
        with self.settings(MEDIA_ROOT=self.temp_media):
            passport_doc = HajiDocument.objects.create(
                haji=self.haji,
                document_type=HajiDocument.TYPE_PASSPORT,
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

            # Accounts staff cannot view/download passport doc
            self.client.force_login(self.accounts_staff)
            self.assertEqual(
                self.client.get(reverse('documents:serve_document', kwargs={'doc_id': passport_doc.pk})).status_code,
                403,
            )
            # Accounts staff CAN view/download payment receipt doc
            resp_rcpt = self.client.get(reverse('documents:serve_document', kwargs={'doc_id': receipt_doc.pk}))
            self.assertEqual(resp_rcpt.status_code, 200)
            resp_rcpt.close()

            # Booking staff CAN view/download passport doc
            self.client.force_login(self.booking_staff)
            resp_pp = self.client.get(reverse('documents:serve_document', kwargs={'doc_id': passport_doc.pk}))
            self.assertEqual(resp_pp.status_code, 200)
            resp_pp.close()
