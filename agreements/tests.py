import io
import json
from decimal import Decimal
from unittest.mock import patch

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from accounts.models import CustomUser
from agents.models import Agent
from agreements.models import ModelAgreement, ModelAgreementEmailLog, ModelAgreementRevision
from bookings.models import Booking
from bulk_imports.models import BulkImportBatch
from hajis.models import Haji
from packages.models import Package
from payments.models import PaymentReceipt, PaymentTransaction
from payments.services import record_payment
from platform_core.tenant_provisioning import TenantProvisioningService
from subscriptions.models import CompanySubscription
from tenant_core.state import use_tenant
from tenant_core.test_utils import MultiTenantTestCase


MINIMAL_PDF_BYTES = (
    b'%PDF-1.4\n'
    b'1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n'
    b'2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n'
    b'3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>endobj\n'
    b'xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n'
    b'trailer<< /Size 4 /Root 1 0 R >>\nstartxref\n188\n%%EOF\n'
)


class AgreementsOptionalFieldsAndPdfTests(MultiTenantTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = CustomUser.objects.create_user(
            username='admin_agr',
            email='admin_agr@test.local',
            password='Password@123',
            role=CustomUser.ROLE_COMPANY_ADMIN,
            is_staff=True,
        )
        self.staff_user = CustomUser.objects.create_user(
            username='staff_agr',
            email='staff_agr@test.local',
            password='Password@123',
            role=CustomUser.ROLE_BOOKING_STAFF,
        )
        self.readonly_user = CustomUser.objects.create_user(
            username='ro_agr',
            email='ro_agr@test.local',
            password='Password@123',
            role=CustomUser.ROLE_READ_ONLY,
        )
        self.package = Package.objects.create(
            name='Economy Umrah 2027',
            category=Package.CATEGORY_ECONOMY,
            duration='15 Days',
            standard_rate=Decimal('120000.00'),
            is_active=True,
        )
        self.client.force_login(self.staff_user)

    def test_optional_pan_aadhaar_agent_and_email_registration_edit_and_bulk_import(self):
        # 1. Register Haji WITHOUT PAN, Aadhaar, or Agent, WITH Email + Passport + Package
        resp = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Sulaiman',
                'surname': 'Shaikh',
                'contact_number': '+91 9811122334',
                'email': 'sulaiman@example.com',
                'city': 'Mumbai',
                'country': 'India',
                'passport_number': 'Z9001122',
                'pan_number': '',
                'aadhaar_number': '',
                'agent': '',
                'package': self.package.pk,
                'package_rate': '120000.00',
                'agreement_amount': '115000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': '2026-12-01',
            },
            HTTP_HOST=self.tenant_host,
        )
        haji = Haji.objects.get(full_name='Sulaiman')
        self.assertRedirects(resp, reverse('hajis:detail', kwargs={'pk': haji.pk}), target_status_code=200)
        self.assertEqual(haji.email, 'sulaiman@example.com')
        self.assertEqual(haji.pan_number, '')
        self.assertEqual(haji.aadhaar_number, '')
        self.assertIsNone(haji.assigned_agent)

        # Register second Haji ALSO without PAN/Aadhaar/Agent (blank unique values must NOT collide!)
        resp2 = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Yusuf',
                'surname': 'Qureshi',
                'contact_number': '+91 9811122335',
                'email': '',
                'city': 'Pune',
                'country': 'India',
                'passport_number': 'Z9001123',
                'pan_number': '',
                'aadhaar_number': '',
                'agent': '',
                'package': self.package.pk,
                'package_rate': '120000.00',
                'agreement_amount': '120000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': '2026-12-01',
            },
            HTTP_HOST=self.tenant_host,
        )
        yusuf = Haji.objects.get(full_name='Yusuf')
        self.assertRedirects(resp2, reverse('hajis:detail', kwargs={'pk': yusuf.pk}), target_status_code=200)

        # Edit Sulaiman to update email + assign optional PAN/Aadhaar/Agent later
        ag = Agent.objects.create(name='New Optional Agent', contact_number='+91 9800011223')
        edit_resp = self.client.post(
            reverse('hajis:edit', kwargs={'pk': haji.pk}),
            {
                'full_name': 'Sulaiman',
                'surname': 'Shaikh',
                'contact_number': '+91 9811122334',
                'email': 'sulaiman.updated@example.com',
                'city': 'Mumbai',
                'country': 'India',
                'passport_number': 'Z9001122',
                'pan_number': 'SULAI1234K',
                'pan_holder_name': 'SULAIMAN SHAIKH',
                'aadhaar_number': '999911112222',
                'aadhaar_holder_name': 'Sulaiman Shaikh',
                'agent': ag.pk,
                'package': self.package.pk,
                'package_rate': '120000.00',
                'agreement_amount': '115000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': '2026-12-01',
            },
            HTTP_HOST=self.tenant_host,
        )
        self.assertRedirects(edit_resp, reverse('hajis:detail', kwargs={'pk': haji.pk}))
        haji.refresh_from_db()
        self.assertEqual(haji.email, 'sulaiman.updated@example.com')
        self.assertEqual(haji.pan_number, 'SULAI1234K')
        self.assertEqual(haji.aadhaar_number, 'XXXXXXXX2222')
        self.assertEqual(haji.assigned_agent.pk, ag.pk)

        # 2. Bulk CSV Import WITHOUT PAN, Aadhaar, or Agent AND WITH Email
        with override_settings(BULK_IMPORT_SYNC=True):
            csv_data = (
                'Full Name,Mobile,Email,Passport No,PAN,Aadhaar,Agent,Package\n'
                'Nadeem CSV,9877665544,nadeem@example.com,Z8881122,,,,Economy Umrah 2027\n'
            ).encode('utf-8')
            up = self.client.post(
                reverse('bulk_imports:upload'),
                {'import_file': SimpleUploadedFile('optional_import.csv', csv_data)},
                HTTP_HOST=self.tenant_host,
            )
            self.assertEqual(up.status_code, 302)
            batch = BulkImportBatch.objects.order_by('-id').first()
            self.assertEqual(batch.ready_count, 1)
            self.client.post(
                reverse('bulk_imports:preview', args=[batch.pk]),
                {'action': 'confirm_import', 'confirm_checkbox': '1'},
                HTTP_HOST=self.tenant_host,
            )
            nadeem = Haji.objects.get(full_name='Nadeem CSV')
            self.assertEqual(nadeem.email, 'nadeem@example.com')
            self.assertEqual(nadeem.pan_number, '')
            self.assertIsNone(nadeem.assigned_agent)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', EMAIL_SYNC_ONLY=True)
    def test_model_agreement_lifecycle_preview_email_rbac_and_tenant_isolation(self):
        haji = Haji.objects.create(
            full_name='Tariq Agreement',
            surname='Khan',
            contact_number='+91 9822211100',
            email='tariq@example.com',
            passport_number='Z7654321',
            city='Mumbai',
            country='India',
        )

        # Reject non-PDF upload
        bad_up = self.client.post(
            reverse('agreements:upload'),
            {
                'haji': haji.pk,
                'title': 'Fake File',
                'agreement_number': 'AGR-BAD',
                'agreement_date': '2026-12-01',
                'status': ModelAgreement.STATUS_UPLOADED,
                'pdf_file': SimpleUploadedFile('notpdf.pdf', b'HELLO NOT A PDF'),
            },
            HTTP_HOST=self.tenant_host,
        )
        self.assertEqual(bad_up.status_code, 200)
        self.assertIn('pdf_file', bad_up.context['form'].errors)

        # Upload valid PDF agreement
        up_resp = self.client.post(
            reverse('agreements:upload'),
            {
                'haji': haji.pk,
                'title': 'Hajj 2027 Service Model Agreement',
                'agreement_number': 'ALMUQ/2027/01',
                'agreement_date': '2026-12-02',
                'status': ModelAgreement.STATUS_UPLOADED,
                'description': 'Standard terms and conditions.',
                'pdf_file': SimpleUploadedFile('agreement_v1.pdf', MINIMAL_PDF_BYTES, content_type='application/pdf'),
            },
            HTTP_HOST=self.tenant_host,
        )
        agr = ModelAgreement.objects.get()
        self.assertEqual(agr.agreement_id, 'AGR-0001')
        self.assertRedirects(up_resp, reverse('agreements:detail', kwargs={'pk': agr.pk}))
        self.assertEqual(agr.revisions.count(), 1)

        # Preview PDF page + raw authenticated PDF response + Download
        prev_page = self.client.get(reverse('agreements:preview', kwargs={'pk': agr.pk}), HTTP_HOST=self.tenant_host)
        self.assertEqual(prev_page.status_code, 200)
        self.assertContains(prev_page, 'pdfPrevPage')

        file_resp = self.client.get(reverse('agreements:file', kwargs={'pk': agr.pk}), HTTP_HOST=self.tenant_host)
        self.assertEqual(file_resp.status_code, 200)
        self.assertEqual(file_resp['X-Frame-Options'], 'SAMEORIGIN')
        self.assertTrue(b''.join(file_resp.streaming_content).startswith(b'%PDF-'))

        # Replace PDF with v2 -> status becomes Revised + revision logged
        rep_resp = self.client.post(
            reverse('agreements:replace_pdf', kwargs={'pk': agr.pk}),
            {
                'pdf_file': SimpleUploadedFile('agreement_v2.pdf', MINIMAL_PDF_BYTES, content_type='application/pdf'),
                'revision_notes': 'Updated flight timing clause',
            },
            HTTP_HOST=self.tenant_host,
        )
        self.assertRedirects(rep_resp, reverse('agreements:detail', kwargs={'pk': agr.pk}))
        agr.refresh_from_db()
        self.assertEqual(agr.status, ModelAgreement.STATUS_REVISED)
        self.assertEqual(agr.revisions.count(), 2)

        # Share via Email (auto-populated recipient -> editable -> sends with PDF attachment)
        mail.outbox.clear()
        share_get = self.client.get(reverse('agreements:share_email', kwargs={'pk': agr.pk}), HTTP_HOST=self.tenant_host)
        self.assertContains(share_get, 'tariq@example.com')

        share_post = self.client.post(
            reverse('agreements:share_email', kwargs={'pk': agr.pk}),
            {
                'recipient_email': 'tariq@example.com',
                'cc_emails': 'office@example.com',
                'subject': 'Your Model Agreement – Al Muqaddas Tours & Travels',
                'message_body': 'Assalamu Alaikum, please find attached agreement.',
            },
            HTTP_HOST=self.tenant_host,
        )
        self.assertRedirects(share_post, reverse('agreements:detail', kwargs={'pk': agr.pk}))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(len(mail.outbox[0].attachments), 1)
        agr.refresh_from_db()
        self.assertEqual(agr.status, ModelAgreement.STATUS_SHARED)
        email_log = ModelAgreementEmailLog.objects.get(agreement=agr)
        self.assertEqual(email_log.status, ModelAgreementEmailLog.STATUS_SENT)

        # Email failure must record Failed status & reason (never Sent!)
        with patch('agreements.services.EmailMessage.send', side_effect=RuntimeError('SMTP refused')):
            self.client.post(
                reverse('agreements:share_email', kwargs={'pk': agr.pk}),
                {
                    'recipient_email': 'fail@example.com',
                    'cc_emails': '',
                    'subject': 'Retry',
                    'message_body': 'Test failure path',
                },
                HTTP_HOST=self.tenant_host,
            )
        fail_log = ModelAgreementEmailLog.objects.get(recipient_email='fail@example.com')
        self.assertEqual(fail_log.status, ModelAgreementEmailLog.STATUS_FAILED)
        self.assertIn('SMTP refused', fail_log.failure_reason)

        # Dashboard Agreement Stats & Reports (Excel + PDF)
        dash = self.client.get(reverse('dashboard'), HTTP_HOST=self.tenant_host)
        self.assertContains(dash, 'Total Agreements:')
        rep_xls = self.client.get(reverse('agreements:reports') + '?export=excel', HTTP_HOST=self.tenant_host)
        self.assertEqual(rep_xls.status_code, 200)
        rep_pdf = self.client.get(reverse('agreements:reports') + '?export=pdf', HTTP_HOST=self.tenant_host)
        self.assertTrue(rep_pdf.content.startswith(b'%PDF-'))

        # RBAC: Booking Staff cannot delete Agreement; Read-Only cannot upload/email; Admin can delete
        del_denied = self.client.post(reverse('agreements:delete', kwargs={'pk': agr.pk}), HTTP_HOST=self.tenant_host)
        self.assertEqual(del_denied.status_code, 403)

        self.client.force_login(self.readonly_user)
        self.assertEqual(self.client.get(reverse('agreements:upload'), HTTP_HOST=self.tenant_host).status_code, 403)
        self.assertEqual(self.client.get(reverse('agreements:share_email', kwargs={'pk': agr.pk}), HTTP_HOST=self.tenant_host).status_code, 403)

        # Tenant isolation: second tenant cannot access Tenant A's agreement
        other_company = TenantProvisioningService.provision_company(
            name='Zaytun Tours',
            short_name='Zaytun',
            slug='zaytun',
            subdomain='zaytun',
            official_email='z@test.local',
            admin_username='zadmin',
            admin_password='Password@123',
            plan=self.plan,
            subscription_status=CompanySubscription.STATUS_ACTIVE,
        )
        with use_tenant(other_company, other_company.db_config.db_alias):
            self.assertEqual(ModelAgreement.objects.count(), 0)
            self.assertEqual(self.client.get(reverse('agreements:detail', kwargs={'pk': agr.pk}), HTTP_HOST='zaytun.localhost').status_code, 302)

        # Admin confirms delete cleanly
        self.client.force_login(self.admin_user)
        del_ok = self.client.post(reverse('agreements:delete', kwargs={'pk': agr.pk}), HTTP_HOST=self.tenant_host)
        self.assertRedirects(del_ok, reverse('agreements:list'))
        self.assertFalse(ModelAgreement.objects.filter(pk=agr.pk).exists())

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_all_redesigned_pdfs_and_immutable_historical_receipt_values(self):
        haji = Haji.objects.create(
            full_name='Kamran PDF',
            surname='Patel',
            contact_number='+91 9833344455',
            email='kamran@example.com',
            passport_number='Z1112233',
            city='Mumbai',
            country='India',
        )
        booking = Booking.objects.create(
            haji=haji,
            package=self.package,
            agent=None,
            package_name_snapshot=self.package.name,
            package_rate_snapshot=self.package.standard_rate,
            agreement_amount=Decimal('120000.00'),
            room_sharing='4 Sharing (Quad)',
        )

        # Payment 1: Rs 50,000 -> Previous 0, Current 50k, Total 50k, Remaining 70k
        txn1 = record_payment(
            booking=booking,
            payment_mode=PaymentTransaction.MODE_CASH,
            transaction_date='2026-12-01',
            amount=Decimal('50000.00'),
            user=self.admin_user,
        )
        rec1 = txn1.receipt
        self.assertEqual(rec1.snapshot_previous_paid, Decimal('0.00'))
        self.assertEqual(rec1.snapshot_current_amount, Decimal('50000.00'))
        self.assertEqual(rec1.snapshot_total_received, Decimal('50000.00'))
        self.assertEqual(rec1.snapshot_remaining_balance, Decimal('70000.00'))

        # Payment 2: Rs 30,000 -> Previous 50k, Current 30k, Total 80k, Remaining 40k
        txn2 = record_payment(
            booking=booking,
            payment_mode=PaymentTransaction.MODE_UPI,
            transaction_date='2026-12-02',
            amount=Decimal('30000.00'),
            reference_no='UPI998877',
            user=self.admin_user,
        )
        rec2 = txn2.receipt
        self.assertEqual(rec2.snapshot_previous_paid, Decimal('50000.00'))
        self.assertEqual(rec2.snapshot_current_amount, Decimal('30000.00'))
        self.assertEqual(rec2.snapshot_total_received, Decimal('80000.00'))
        self.assertEqual(rec2.snapshot_remaining_balance, Decimal('40000.00'))

        # CRITICAL: Re-check Receipt #1 snapshot after Payment #2 — must remain UNCHANGED!
        rec1.refresh_from_db()
        self.assertEqual(rec1.snapshot_total_received, Decimal('50000.00'))
        self.assertEqual(rec1.snapshot_remaining_balance, Decimal('70000.00'))

        # Verify Receipt HTML + Preview + Email Sharing + WhatsApp URL
        self.client.force_login(self.admin_user)
        rec_page = self.client.get(reverse('payments:receipt', kwargs={'pk': txn1.pk}), HTTP_HOST=self.tenant_host)
        self.assertEqual(rec_page.status_code, 200)
        self.assertContains(rec_page, 'https://wa.me/')
        self.assertContains(rec_page, 'Preview Receipt')

        mail.outbox.clear()
        self.client.post(
            reverse('payments:receipt_email', kwargs={'pk': txn1.pk}),
            {
                'recipient_email': 'kamran@example.com',
                'cc_emails': '',
                'subject': f'Payment Receipt {rec1.receipt_number}',
                'message_body': 'Receipt attached.',
            },
            HTTP_HOST=self.tenant_host,
        )
        self.assertEqual(len(mail.outbox), 1)

        # Verify ALL generated PDF endpoints return valid PDF bytes
        pdf_urls = [
            reverse('hajis:profile_pdf', kwargs={'pk': haji.pk}),
            reverse('hajis:registration_pdf', kwargs={'pk': haji.pk}),
            reverse('hajis:statement_pdf', kwargs={'pk': haji.pk}),
            reverse('hajis:outstanding_pdf', kwargs={'pk': haji.pk}),
            reverse('bookings:confirmation_pdf', kwargs={'pk': booking.pk}),
            reverse('payments:receipt_pdf', kwargs={'pk': txn1.pk}),
            reverse('payments:receipt_pdf', kwargs={'pk': txn2.pk}),
        ]
        for url in pdf_urls:
            res = self.client.get(url, HTTP_HOST=self.tenant_host)
            self.assertEqual(res.status_code, 200, msg=f'Failed URL: {url}')
            self.assertTrue(res.content.startswith(b'%PDF-'), msg=f'Not PDF: {url}')
