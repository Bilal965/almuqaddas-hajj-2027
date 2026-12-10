"""Email sharing services (sync + background thread retaining tenant DB) for Model Agreements & Receipts."""
from concurrent.futures import ThreadPoolExecutor
import logging
import os

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import connections

from audit.utils import log_audit_event
from platform_core.database_management import ensure_tenant_connection
from platform_core.models import Company
from tenant_core.state import get_current_tenant, use_tenant

from .models import ModelAgreement, ModelAgreementEmailLog, ModelAgreementRevision

logger = logging.getLogger('crm')
_EMAIL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix='crm_email')


def default_agreement_email_subject() -> str:
    return 'Your Model Agreement – Al Muqaddas Tours & Travels'


def default_agreement_email_body() -> str:
    return (
        'Dear Haji,\n\n'
        'Assalamu Alaikum,\n\n'
        'Please find attached your Model Agreement PDF for your records.\n\n'
        'Kindly review the agreement and contact our office if you have any questions or require assistance.\n\n'
        'Thank you for choosing Al Muqaddas Tours & Travels.\n\n'
        'Regards,\n'
        'Al Muqaddas Tours & Travels'
    )


def default_receipt_email_body(txn, receipt) -> str:
    return (
        f'Dear {txn.haji.display_name},\n\n'
        'Assalamu Alaikum,\n\n'
        f'Please find attached your official Payment Receipt ({receipt.receipt_number}) '
        f'for {txn.booking.package_name_snapshot}.\n\n'
        'Thank you for choosing Al Muqaddas Tours & Travels.\n\n'
        'Regards,\n'
        'Al Muqaddas Tours & Travels'
    )


def _deliver_email_log(email_log_id: int, pdf_bytes: bytes = None, file_path: str = ''):
    log_entry = ModelAgreementEmailLog.objects.select_related('agreement', 'haji').get(pk=email_log_id)
    try:
        msg = EmailMessage(
            subject=log_entry.subject,
            body=log_entry.message_body,
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@localhost'),
            to=[log_entry.recipient_email],
            cc=[c.strip() for c in log_entry.cc_emails.split(',') if c.strip()],
        )
        filename = log_entry.attachment_filename or 'document.pdf'
        if pdf_bytes is not None:
            msg.attach(filename, pdf_bytes, 'application/pdf')
        elif file_path and os.path.exists(file_path):
            with open(file_path, 'rb') as fp:
                msg.attach(filename, fp.read(), 'application/pdf')
        else:
            raise FileNotFoundError('Attached PDF file is missing on disk.')

        sent_count = msg.send(fail_silently=False)
        if sent_count and int(sent_count) >= 1:
            log_entry.status = ModelAgreementEmailLog.STATUS_SENT
            log_entry.failure_reason = ''
            log_entry.save(update_fields=['status', 'failure_reason'])
            if log_entry.agreement_id:
                agr = log_entry.agreement
                if agr.status in {ModelAgreement.STATUS_DRAFT, ModelAgreement.STATUS_UPLOADED, ModelAgreement.STATUS_REVISED}:
                    agr.status = ModelAgreement.STATUS_SHARED
                    agr.save(update_fields=['status', 'updated_at'])
                ModelAgreementRevision.objects.create(
                    agreement=agr,
                    revision_number=(agr.revisions.first().revision_number + 1) if agr.revisions.exists() else 1,
                    action='SHARED_EMAIL',
                    original_filename=filename,
                    notes=f'Shared via email to {log_entry.recipient_email}',
                    performed_by=log_entry.sent_by,
                )
        else:
            log_entry.status = ModelAgreementEmailLog.STATUS_FAILED
            log_entry.failure_reason = 'Email provider did not confirm delivery (0 messages accepted).'
            log_entry.save(update_fields=['status', 'failure_reason'])
    except Exception as exc:
        log_entry.status = ModelAgreementEmailLog.STATUS_FAILED
        log_entry.failure_reason = str(exc)[:1000]
        log_entry.save(update_fields=['status', 'failure_reason'])
    return log_entry


def _bg_deliver_email(company_id: int, email_log_id: int, pdf_bytes: bytes = None, file_path: str = ''):
    try:
        company = Company.objects.using('default').select_related('db_config').get(pk=company_id)
        alias = ensure_tenant_connection(company)
        with use_tenant(company, alias):
            _deliver_email_log(email_log_id, pdf_bytes=pdf_bytes, file_path=file_path)
    except Exception as exc:
        logger.warning('Background email delivery error log_id=%s: %s', email_log_id, exc)
    finally:
        for conn in connections.all():
            try:
                conn.close_if_unusable_or_obsolete()
            except Exception:
                pass


def send_agreement_email(
    agreement: ModelAgreement,
    recipient_email: str,
    cc_list: list,
    subject: str,
    message_body: str,
    user,
    request=None,
    sync: bool = False,
) -> ModelAgreementEmailLog:
    if not agreement.pdf_file or not os.path.exists(agreement.pdf_file.path):
        raise FileNotFoundError('Model Agreement PDF file does not exist on storage.')

    attach_name = os.path.basename(agreement.original_filename or f'{agreement.agreement_id}.pdf')
    log_entry = ModelAgreementEmailLog.objects.create(
        agreement=agreement,
        agreement_code=agreement.agreement_id,
        haji=agreement.haji,
        haji_name=agreement.haji.display_name,
        recipient_email=recipient_email,
        cc_emails=', '.join(cc_list or []),
        subject=subject,
        message_body=message_body,
        attachment_filename=attach_name,
        status=ModelAgreementEmailLog.STATUS_PENDING,
        sent_by=user,
    )

    large_threshold = 2 * 1024 * 1024  # 2 MB background dispatch threshold
    company = get_current_tenant()
    should_bg = (not sync) and (agreement.file_size or 0) > large_threshold and company is not None and not getattr(settings, 'EMAIL_SYNC_ONLY', False)

    if should_bg:
        _EMAIL_EXECUTOR.submit(_bg_deliver_email, company.pk, log_entry.pk, None, agreement.pdf_file.path)
    else:
        _deliver_email_log(log_entry.pk, file_path=agreement.pdf_file.path)

    log_entry.refresh_from_db()
    log_audit_event(
        action='AGREEMENT_SHARE_EMAIL',
        model_name='ModelAgreement',
        object_id=agreement.pk,
        object_repr=agreement.agreement_id,
        notes=f'Recipient: {recipient_email} | Status: {log_entry.status}',
        request=request,
    )
    return log_entry


def send_receipt_email(
    txn,
    receipt,
    pdf_bytes: bytes,
    recipient_email: str,
    cc_list: list,
    subject: str,
    message_body: str,
    user,
    request=None,
) -> ModelAgreementEmailLog:
    log_entry = ModelAgreementEmailLog.objects.create(
        payment_receipt=receipt,
        agreement_code=receipt.receipt_number,
        haji=txn.haji,
        haji_name=txn.haji.display_name,
        recipient_email=recipient_email,
        cc_emails=', '.join(cc_list or []),
        subject=subject,
        message_body=message_body,
        attachment_filename=f'{receipt.receipt_number}.pdf',
        status=ModelAgreementEmailLog.STATUS_PENDING,
        sent_by=user,
    )
    _deliver_email_log(log_entry.pk, pdf_bytes=pdf_bytes)
    log_entry.refresh_from_db()
    log_audit_event(
        action='RECEIPT_SHARE_EMAIL',
        model_name='PaymentReceipt',
        object_id=receipt.pk,
        object_repr=receipt.receipt_number,
        notes=f'Recipient: {recipient_email} | Status: {log_entry.status}',
        request=request,
    )
    return log_entry
