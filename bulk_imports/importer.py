"""Atomic chunked execution engine for confirmed BulkImportBatch records."""
import datetime
from decimal import Decimal
import logging
from typing import Optional

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone

from agents.models import Agent
from audit.utils import log_audit_event
from bookings.models import Booking
from hajis.models import Haji
from packages.models import Package
from payments.models import PaymentReceipt, PaymentTransaction
from tenant_core.permissions import enforce_haji_quota
from tenant_core.state import get_current_tenant

from .models import BulkImportBatch, BulkImportRow

logger = logging.getLogger('crm')


def _to_date(iso_str: str):
    if not iso_str:
        return None
    try:
        return datetime.date.fromisoformat(str(iso_str).strip()[:10])
    except ValueError:
        return None


def _import_single_row(row_obj: BulkImportRow, batch: BulkImportBatch, actor_user) -> None:
    """Create Haji, Booking (with Agent & Package snapshot), and optional initial Payment atomically."""
    if row_obj.execution_status == BulkImportRow.EXEC_IMPORTED and row_obj.created_haji_id:
        return

    payload = row_obj.get_normalized_payload()
    if not payload or not payload.get('full_name'):
        raise ValueError('Normalized row payload is missing or corrupted.')

    company = get_current_tenant()
    if company is not None:
        enforce_haji_quota(company)

    agent_id = payload.get('agent_id') or row_obj.resolved_agent_id
    package_id = payload.get('package_id') or row_obj.resolved_package_id
    agent = Agent.objects.filter(pk=agent_id, is_active=True).first() if agent_id else None
    package = Package.objects.filter(pk=package_id, is_active=True).first() if package_id else None

    if not agent:
        raise ValueError('Mandatory active Agent could not be resolved.')
    if not package:
        raise ValueError('Mandatory active Package could not be resolved.')

    haji = Haji(
        full_name=payload.get('full_name', ''),
        surname=payload.get('surname', ''),
        given_name=payload.get('given_name', ''),
        gender=payload.get('gender', ''),
        date_of_birth=_to_date(payload.get('date_of_birth', '')),
        place_of_birth=payload.get('place_of_birth', ''),
        father_name=payload.get('father_name', ''),
        mother_name=payload.get('mother_name', ''),
        nationality=payload.get('nationality', '') or 'Indian',
        contact_number=payload.get('contact_number', ''),
        emergency_contact_number=payload.get('emergency_contact_number', ''),
        house_number=payload.get('house_number', ''),
        floor_number=payload.get('floor_number', ''),
        street_building=payload.get('street_building', ''),
        area_locality=payload.get('area_locality', ''),
        city=payload.get('city', ''),
        district=payload.get('district', ''),
        state=payload.get('state', ''),
        pin_code=payload.get('pin_code', ''),
        country=payload.get('country', '') or 'India',
        full_address=payload.get('full_address', ''),
        passport_number=payload.get('passport_number', ''),
        passport_holder_name=payload.get('passport_holder_name', ''),
        passport_type=payload.get('passport_type', ''),
        passport_issuing_authority=payload.get('passport_issuing_authority', ''),
        passport_issue_date=_to_date(payload.get('passport_issue_date', '')),
        passport_issue_place=payload.get('passport_issue_place', ''),
        passport_expiry_date=_to_date(payload.get('passport_expiry_date', '')),
        passport_front_ref=payload.get('passport_front_ref', ''),
        passport_back_ref=payload.get('passport_back_ref', ''),
        pan_number=payload.get('pan_number', ''),
        pan_holder_name=payload.get('pan_holder_name', ''),
        pan_father_name=payload.get('pan_father_name', ''),
        pan_dob=_to_date(payload.get('pan_dob', '')),
        pan_verification_status=payload.get('pan_verification_status', ''),
        pan_linked_status=payload.get('pan_linked_status', Haji.VERIFY_PENDING) or Haji.VERIFY_PENDING,
        pan_doc_ref=payload.get('pan_doc_ref', ''),
        aadhaar_number=payload.get('aadhaar_number', ''),
        aadhaar_holder_name=payload.get('aadhaar_holder_name', ''),
        aadhaar_dob=_to_date(payload.get('aadhaar_dob', '')),
        aadhaar_year_of_birth=payload.get('aadhaar_year_of_birth', ''),
        aadhaar_gender=payload.get('aadhaar_gender', ''),
        aadhaar_address=payload.get('aadhaar_address', ''),
        aadhaar_verification_status=payload.get('aadhaar_verification_status', ''),
        aadhaar_linked_status=payload.get('aadhaar_linked_status', Haji.VERIFY_PENDING) or Haji.VERIFY_PENDING,
        aadhaar_doc_front_ref=payload.get('aadhaar_doc_front_ref', ''),
        aadhaar_doc_back_ref=payload.get('aadhaar_doc_back_ref', ''),
        departure_place=payload.get('departure_place', ''),
        arrival_place=payload.get('arrival_place', ''),
        tentative_departure_date=_to_date(payload.get('tentative_departure_date', '')),
        tentative_arrival_date=_to_date(payload.get('tentative_arrival_date', '')),
        created_by=actor_user,
        updated_by=actor_user,
    )
    haji.save()

    remark_parts = [
        payload.get('package_notes', ''),
        f'Flight: {payload.get("flight_number")}' if payload.get('flight_number') else '',
        f'Airline: {payload.get("airline")}' if payload.get('airline') else '',
        payload.get('notes', ''),
        f'Imported via Bulk Batch {batch.batch_code}',
    ]
    booking_remarks = ' | '.join(part for part in remark_parts if part)

    agreement_dec = Decimal(payload.get('agreement_amount') or package.standard_rate or '0.00').quantize(Decimal('0.01'))
    booking = Booking.objects.create(
        haji=haji,
        package=package,
        agent=agent,
        agent_assigned_at=timezone.now(),
        package_name_snapshot=package.name,
        package_rate_snapshot=package.standard_rate,
        agreement_amount=agreement_dec,
        room_sharing=payload.get('room_sharing') or '4 Sharing (Quad)',
        booking_date=timezone.localdate(),
        booking_remarks=booking_remarks,
        created_by=actor_user,
        updated_by=actor_user,
    )

    advance_dec = Decimal(payload.get('advance_amount') or '0.00').quantize(Decimal('0.01'))
    if advance_dec > Decimal('0.00'):
        txn = PaymentTransaction.objects.create(
            booking=booking,
            haji=haji,
            payment_mode=payload.get('payment_mode') or PaymentTransaction.MODE_CASH,
            transaction_date=_to_date(payload.get('payment_date', '')) or timezone.localdate(),
            reference_no=payload.get('payment_reference_no', ''),
            amount=advance_dec,
            remarks=payload.get('payment_remarks') or f'Initial advance from Bulk Import {batch.batch_code}',
            status=PaymentTransaction.STATUS_SUCCESS,
            created_by=actor_user,
            updated_by=actor_user,
        )
        PaymentReceipt.objects.create(
            transaction=txn,
            uploaded_by=actor_user,
        )
        booking.recalculate_financials(save=True)

    row_obj.execution_status = BulkImportRow.EXEC_IMPORTED
    row_obj.created_haji = haji
    row_obj.created_booking = booking
    row_obj.execution_note = f'Created Haji #{haji.serial_number} & Booking #{booking.pk}'
    row_obj.save(update_fields=['execution_status', 'created_haji', 'created_booking', 'execution_note'])


def execute_bulk_import_batch(batch_id: int, actor_user_id: Optional[int] = None) -> BulkImportBatch:
    """
    Execute all READY rows in chunked transactions with idempotency,
    marking duplicates/errors/needs-review as SKIPPED unless already imported.
    """
    from accounts.models import CustomUser

    batch = BulkImportBatch.objects.get(pk=batch_id)
    actor_user = CustomUser.objects.filter(pk=actor_user_id).first() if actor_user_id else batch.confirmed_by

    batch.status = BulkImportBatch.STATUS_PROCESSING
    if not batch.started_at:
        batch.started_at = timezone.now()
    batch.save(update_fields=['status', 'started_at', 'updated_at'])

    # Mark non-ready rows as SKIPPED unless already imported on a prior pass
    BulkImportRow.objects.filter(
        batch=batch,
        execution_status=BulkImportRow.EXEC_PENDING,
    ).exclude(
        category=BulkImportRow.CAT_READY,
    ).update(
        execution_status=BulkImportRow.EXEC_SKIPPED,
        execution_note='Skipped automatically based on validation status.',
    )

    chunk_size = int(getattr(settings, 'BULK_IMPORT_BATCH_SIZE', 50))
    pending_ready_ids = list(
        BulkImportRow.objects.filter(
            batch=batch,
            category=BulkImportRow.CAT_READY,
            execution_status__in=[BulkImportRow.EXEC_PENDING, BulkImportRow.EXEC_FAILED],
        )
        .order_by('row_number', 'id')
        .values_list('pk', flat=True)
    )

    quota_halted_msg = ''
    for start in range(0, len(pending_ready_ids), chunk_size):
        chunk_ids = pending_ready_ids[start:start + chunk_size]
        rows = list(BulkImportRow.objects.filter(pk__in=chunk_ids).order_by('row_number', 'id'))
        for row_obj in rows:
            if row_obj.execution_status == BulkImportRow.EXEC_IMPORTED and row_obj.created_haji_id:
                continue
            try:
                with transaction.atomic():
                    _import_single_row(row_obj, batch, actor_user)
            except PermissionDenied as quota_exc:
                quota_halted_msg = str(quota_exc)
                row_obj.execution_status = BulkImportRow.EXEC_FAILED
                row_obj.execution_note = quota_halted_msg
                row_obj.errors_json = list(row_obj.errors_json or []) + [quota_halted_msg]
                row_obj.save(update_fields=['execution_status', 'execution_note', 'errors_json'])
                break
            except (IntegrityError, ValueError, Exception) as exc:
                err_msg = f'Import failed on Row {row_obj.row_number}: {exc}'
                row_obj.execution_status = BulkImportRow.EXEC_FAILED
                row_obj.execution_note = err_msg[:500]
                row_obj.errors_json = list(row_obj.errors_json or []) + [err_msg[:300]]
                row_obj.save(update_fields=['execution_status', 'execution_note', 'errors_json'])

        # Update live progress counters after each chunk
        imported_now = batch.rows.filter(execution_status=BulkImportRow.EXEC_IMPORTED).count()
        skipped_now = batch.rows.filter(execution_status=BulkImportRow.EXEC_SKIPPED).count()
        failed_now = batch.rows.filter(execution_status=BulkImportRow.EXEC_FAILED).count()
        batch.imported_count = imported_now
        batch.skipped_count = skipped_now
        batch.failed_count = failed_now
        batch.processed_count = imported_now + failed_now
        batch.save(
            update_fields=['imported_count', 'skipped_count', 'failed_count', 'processed_count', 'updated_at']
        )
        if quota_halted_msg:
            break

    batch.completed_at = timezone.now()
    if quota_halted_msg and batch.imported_count == 0:
        batch.status = BulkImportBatch.STATUS_FAILED
        batch.last_error = quota_halted_msg
    elif batch.failed_count > 0 or batch.duplicate_count > 0 or batch.error_count > 0 or batch.needs_review_count > 0:
        batch.status = BulkImportBatch.STATUS_PARTIAL
        batch.last_error = quota_halted_msg
    else:
        batch.status = BulkImportBatch.STATUS_COMPLETED

    batch.summary_message = (
        f'Imported {batch.imported_count} Haji records, skipped {batch.skipped_count} '
        f'(duplicates/errors/review), failed {batch.failed_count}.'
    )
    batch.save(update_fields=['status', 'completed_at', 'last_error', 'summary_message', 'updated_at'])

    try:
        log_audit_event(
            action='BULK_IMPORT',
            model_name='BulkImportBatch',
            object_id=batch.pk,
            object_repr=batch.batch_code,
            changes={
                'imported_count': batch.imported_count,
                'skipped_count': batch.skipped_count,
                'failed_count': batch.failed_count,
                'duplicate_count': batch.duplicate_count,
                'status': batch.status,
            },
            notes=f'{batch.summary_message} File: {batch.original_filename}',
        )
    except Exception as log_exc:
        logger.warning('Bulk import audit log error: %s', log_exc)

    return batch
