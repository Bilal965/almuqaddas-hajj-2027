"""Payments (with Idempotency-Key protection), Documents, OCR Review, and Model Agreements APIs."""
import hashlib
import json
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from agreements.models import ModelAgreement, ModelAgreementRevision
from agreements.services import (
    default_agreement_email_body,
    default_agreement_email_subject,
    default_receipt_email_body,
    send_agreement_email,
    send_receipt_email,
)
from audit.models import AuditLog
from audit.utils import log_audit_event
from bookings.models import Booking
from documents.models import DocumentExtraction, HajiDocument
from documents.ocr.matching import find_matching_hajis
from documents.ocr.review_service import build_review_rows, confirm_and_apply_extraction
from documents.tasks import dispatch_document_ocr
from documents.validators import validate_uploaded_file


def _sha256_uploaded(uploaded_file) -> str:
    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else None
    if hasattr(uploaded_file, 'seek'):
        uploaded_file.seek(0)
    h = hashlib.sha256()
    for chunk in uploaded_file.chunks():
        h.update(chunk)
    if pos is not None and hasattr(uploaded_file, 'seek'):
        uploaded_file.seek(pos)
    return h.hexdigest()
from hajis.models import Haji
from payments.models import PaymentTransaction
from payments.services import record_payment, reverse_payment
from payments.views import get_filtered_payments
from reports.pdf_documents import build_payment_receipt_pdf_bytes
from .models import IdempotencyRecord, MobileNotification
from .notifications_service import dispatch_role_notification
from .pagination import StandardResultsSetPagination
from .permissions import CanManageAgreements, CanManagePayments
from .serializers import serialize_agreement, serialize_document, serialize_payment


def _check_idempotency(request, endpoint: str):
    key = (request.META.get('HTTP_IDEMPOTENCY_KEY') or request.data.get('idempotency_key') or '').strip()
    if not key:
        return None, None
    payload_hash = hashlib.sha256(json.dumps(dict(request.data), sort_keys=True, default=str).encode('utf-8')).hexdigest()
    existing = IdempotencyRecord.objects.filter(user=request.user, key=key, endpoint=endpoint).first()
    if existing:
        if existing.request_hash != payload_hash:
            return key, Response(
                {'detail': 'Idempotency-Key reused with different payment parameters.'},
                status=status.HTTP_409_CONFLICT,
            )
        return key, Response(existing.response_body, status=existing.response_status)
    return (key, payload_hash), None


# ----------------------------------------------------------------------
# Payments & Receipts APIs (with strict Idempotency)
# ----------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([CanManagePayments])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def payment_list_create_api(request):
    if request.method == 'GET':
        qs, total_collection, _ = get_filtered_payments(request)
        haji_id = request.GET.get('haji_id')
        if haji_id:
            qs = qs.filter(haji_id=haji_id)
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request)
        resp = paginator.get_paginated_response([serialize_payment(t) for t in page])
        resp.data['total_collection'] = str(total_collection)
        return resp

    idem_meta, cached_resp = _check_idempotency(request, 'POST:/api/v1/payments/')
    if cached_resp is not None:
        return cached_resp

    booking_id = request.data.get('booking_id')
    haji_id = request.data.get('haji_id')
    if booking_id:
        booking = get_object_or_404(Booking, pk=booking_id, haji__is_deleted=False)
    elif haji_id:
        booking = Booking.objects.filter(haji_id=haji_id, is_active=True, haji__is_deleted=False).first()
        if not booking:
            return Response(
                {'detail': 'This Haji does not have an active package booking yet.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
    else:
        return Response({'detail': 'Either booking_id or haji_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

    payment_mode = str(request.data.get('payment_mode') or PaymentTransaction.MODE_CASH).strip().upper()
    valid_modes = {c[0] for c in PaymentTransaction.MODE_CHOICES}
    if payment_mode not in valid_modes:
        return Response({'detail': f'Invalid payment_mode "{payment_mode}".'}, status=status.HTTP_400_BAD_REQUEST)

    txn_date_raw = request.data.get('transaction_date')
    txn_date = parse_date(str(txn_date_raw)) if txn_date_raw else timezone.localdate()
    if txn_date is None:
        return Response({'detail': 'Invalid transaction_date. Use YYYY-MM-DD.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        amount = Decimal(str(request.data.get('amount') or '0')).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return Response({'detail': 'Invalid payment amount.'}, status=status.HTTP_400_BAD_REQUEST)

    reference_no = str(request.data.get('reference_no') or '').strip()
    remarks = str(request.data.get('remarks') or '').strip()
    receipt_file = request.FILES.get('receipt_file')
    receipt_mime = None
    if receipt_file:
        try:
            receipt_mime = validate_uploaded_file(receipt_file)
        except ValidationError as exc:
            return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

    try:
        txn = record_payment(
            booking=booking,
            payment_mode=payment_mode,
            transaction_date=txn_date,
            amount=amount,
            user=request.user,
            reference_no=reference_no,
            remarks=remarks,
            receipt_file=receipt_file,
            receipt_mime=receipt_mime,
            request=request,
        )
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

    payload = serialize_payment(txn)
    if isinstance(idem_meta, tuple):
        IdempotencyRecord.objects.create(
            user=request.user,
            key=idem_meta[0],
            endpoint='POST:/api/v1/payments/',
            request_hash=idem_meta[1],
            response_status=status.HTTP_201_CREATED,
            response_body=payload,
        )

    dispatch_role_notification(
        event_type=MobileNotification.EVENT_PAYMENT_RECEIVED,
        title='Payment Recorded',
        body=f'Payment #{txn.sr_no} recorded for {txn.haji.display_name} ({txn.get_payment_mode_display()}).',
        deep_link=f'/payments/{txn.pk}',
        haji_id=txn.haji_id,
        resource_type='payment',
        resource_id=txn.pk,
        exclude_user_id=request.user.pk,
    )
    return Response(payload, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([CanManagePayments])
def payment_detail_api(request, pk: int):
    txn = get_object_or_404(PaymentTransaction.objects.select_related('haji', 'booking', 'receipt'), pk=pk, haji__is_deleted=False)
    return Response(serialize_payment(txn))


@api_view(['POST'])
@permission_classes([CanManagePayments])
def payment_reverse_api(request, pk: int):
    if not request.user.can_reverse_payments:
        return Response({'detail': 'You do not have permission to reverse payments.'}, status=status.HTTP_403_FORBIDDEN)
    txn = get_object_or_404(PaymentTransaction, pk=pk, haji__is_deleted=False)
    reason = str(request.data.get('reason') or '').strip()
    try:
        reverse_payment(txn, reason=reason, user=request.user, request=request)
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
    txn.refresh_from_db()
    return Response(serialize_payment(txn))


@api_view(['GET'])
@permission_classes([CanManagePayments])
def payment_receipt_pdf_api(request, pk: int):
    txn = get_object_or_404(PaymentTransaction.objects.select_related('haji', 'booking', 'receipt'), pk=pk, haji__is_deleted=False)
    receipt = getattr(txn, 'receipt', None)
    pdf_bytes = build_payment_receipt_pdf_bytes(txn, receipt)
    filename = f'Receipt_{receipt.receipt_number if receipt else txn.sr_no}.pdf'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{filename}"'
    return resp


@api_view(['POST'])
@permission_classes([CanManagePayments])
def payment_receipt_email_api(request, pk: int):
    txn = get_object_or_404(PaymentTransaction.objects.select_related('haji', 'booking', 'receipt'), pk=pk, haji__is_deleted=False)
    receipt = getattr(txn, 'receipt', None)
    recipient = str(request.data.get('recipient_email') or txn.haji.email or '').strip()
    if not recipient:
        return Response({'detail': 'Recipient email address is required.'}, status=status.HTTP_400_BAD_REQUEST)
    cc_raw = request.data.get('cc') or []
    cc_list = [c.strip() for c in (cc_raw.split(',') if isinstance(cc_raw, str) else cc_raw) if c.strip()]
    subject = str(request.data.get('subject') or f'Payment Receipt {receipt.receipt_number if receipt else txn.sr_no}').strip()
    message_body = str(request.data.get('message') or default_receipt_email_body(txn, receipt)).strip()
    pdf_bytes = build_payment_receipt_pdf_bytes(txn, receipt)
    email_log = send_receipt_email(txn, receipt, pdf_bytes, recipient, cc_list, subject, message_body, request.user, request=request)
    return Response({'id': email_log.pk, 'status': email_log.status, 'failure_reason': email_log.failure_reason})


# ----------------------------------------------------------------------
# Documents & OCR Extraction APIs
# ----------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def document_list_create_api(request):
    if request.method == 'GET':
        qs = HajiDocument.objects.select_related('haji', 'uploaded_by').order_by('-uploaded_at')
        haji_id = request.GET.get('haji_id')
        doc_type = (request.GET.get('document_type') or '').strip()
        q = (request.GET.get('q') or '').strip()
        if haji_id:
            qs = qs.filter(haji_id=haji_id)
        else:
            qs = qs.filter(haji__isnull=False, haji__is_deleted=False)
        if doc_type:
            qs = qs.filter(document_type=doc_type)
        if q:
            qs = qs.filter(Q(original_filename__icontains=q) | Q(title__icontains=q) | Q(haji__full_name__icontains=q))
        allowed = [d for d in qs[:200] if request.user.can_access_document_type(d.document_type)]
        return Response({'results': [serialize_document(d) for d in allowed]})

    uploaded_file = request.FILES.get('file')
    if not uploaded_file:
        return Response({'detail': 'Document file is required.'}, status=status.HTTP_400_BAD_REQUEST)

    doc_type = str(request.data.get('document_type') or HajiDocument.TYPE_OTHER).strip().upper()
    if doc_type in (
        HajiDocument.TYPE_PASSPORT_FRONT,
        HajiDocument.TYPE_PASSPORT_BACK,
        HajiDocument.TYPE_PASSPORT,
        HajiDocument.TYPE_PAN_CARD,
        HajiDocument.TYPE_AADHAAR_FRONT,
        HajiDocument.TYPE_AADHAAR_BACK,
        HajiDocument.TYPE_AADHAAR,
    ):
        if not request.user.can_upload_identity_docs:
            return Response({'detail': 'Not authorized to upload identity documents.'}, status=status.HTTP_403_FORBIDDEN)
    elif not request.user.can_manage_operations and not request.user.can_manage_hajis:
        return Response({'detail': 'Not authorized to upload documents.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        mime_type = validate_uploaded_file(uploaded_file)
        file_size = getattr(uploaded_file, 'size', 0) or 0
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

    haji = None
    haji_id = request.data.get('haji_id')
    if haji_id:
        haji = get_object_or_404(Haji, pk=haji_id)

    doc = HajiDocument.objects.create(
        haji=haji,
        draft_key=str(request.data.get('draft_key') or '').strip()[:64],
        document_type=doc_type,
        title=str(request.data.get('title') or '').strip()[:150],
        file=uploaded_file,
        original_filename=uploaded_file.name[:255],
        mime_type=mime_type,
        file_size=file_size,
        file_sha256=_sha256_uploaded(uploaded_file),
        uploaded_by=request.user,
    )

    trigger_ocr = str(request.data.get('trigger_ocr', '1')).lower() in ('1', 'true', 'yes')
    auto_detect = str(request.data.get('auto_detect', '0')).lower() in ('1', 'true', 'yes')
    if trigger_ocr and (doc_type in HajiDocument.OCR_DOCUMENT_TYPES or auto_detect):
        dispatch_document_ocr(doc.pk, sync=True, auto_detect=auto_detect)
        doc.refresh_from_db()

    log_audit_event(
        'DOCUMENT_UPLOAD',
        model_name='HajiDocument',
        object_id=doc.pk,
        object_repr=doc.display_title,
        notes='Uploaded via Mobile API',
        user=request.user,
        request=request,
    )
    return Response(serialize_document(doc), status=status.HTTP_201_CREATED)


@api_view(['GET', 'DELETE'])
@permission_classes([IsAuthenticated])
def document_detail_api(request, pk: int):
    doc = get_object_or_404(HajiDocument, pk=pk)
    if not request.user.can_access_document_type(doc.document_type):
        return Response({'detail': 'Not authorized to access this document.'}, status=status.HTTP_403_FORBIDDEN)
    if request.method == 'DELETE':
        if not (request.user.can_upload_identity_docs or request.user.can_manage_operations):
            return Response({'detail': 'Not authorized to delete documents.'}, status=status.HTTP_403_FORBIDDEN)
        doc_title = doc.display_title
        doc.file.delete(save=False)
        doc.delete()
        log_audit_event('DOCUMENT_DELETE', model_name='HajiDocument', object_id=pk, object_repr=doc_title, user=request.user, request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)
    return Response(serialize_document(doc))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def document_download_api(request, pk: int):
    doc = get_object_or_404(HajiDocument, pk=pk)
    if not request.user.can_access_document_type(doc.document_type):
        return Response({'detail': 'Not authorized to access this document.'}, status=status.HTTP_403_FORBIDDEN)
    if not doc.file:
        return Response({'detail': 'File not found on storage.'}, status=status.HTTP_404_NOT_FOUND)
    as_attachment = request.GET.get('download') == '1'
    resp = FileResponse(doc.file.open('rb'), content_type=doc.mime_type or 'application/octet-stream')
    disp = 'attachment' if as_attachment else 'inline'
    resp['Content-Disposition'] = f'{disp}; filename="{doc.original_filename}"'
    return resp


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def document_ocr_status_api(request, pk: int):
    doc = get_object_or_404(HajiDocument, pk=pk)
    if not request.user.can_access_document_type(doc.document_type):
        return Response({'detail': 'Not authorized to access this document.'}, status=status.HTTP_403_FORBIDDEN)
    extraction = doc.latest_extraction
    can_sensitive = bool(request.user.can_view_sensitive_identity)
    fields = extraction.get_extracted_data() if extraction else {}
    review_rows = build_review_rows(doc, extraction, target_haji=doc.haji, can_view_sensitive=can_sensitive) if extraction else []
    matches = find_matching_hajis(fields, current_haji=doc.haji) if fields else []
    return Response(
        {
            'document': serialize_document(doc),
            'extraction_id': extraction.pk if extraction else None,
            'ocr_provider': extraction.ocr_provider if extraction else '',
            'review_rows': review_rows,
            'proposed_hajis': [
                {
                    'haji_id': m['haji'].pk,
                    'name': m['haji'].display_name,
                    'registration_number': f'HAJ-{m["haji"].serial_number:04d}',
                    'reason': m.get('reason', ''),
                    'score': m.get('score', 0),
                }
                for m in matches
            ],
        }
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def document_ocr_retry_api(request, pk: int):
    doc = get_object_or_404(HajiDocument, pk=pk)
    if not (request.user.can_upload_identity_docs or request.user.can_manage_operations):
        return Response({'detail': 'Not authorized to retry OCR.'}, status=status.HTTP_403_FORBIDDEN)
    auto_detect = str(request.data.get('auto_detect', '0')).lower() in ('1', 'true', 'yes')
    dispatch_document_ocr(doc.pk, force=True, sync=True, auto_detect=auto_detect)
    doc.refresh_from_db()
    return Response(serialize_document(doc))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def document_ocr_confirm_api(request, pk: int):
    doc = get_object_or_404(HajiDocument, pk=pk)
    if not (request.user.can_manage_hajis or request.user.can_manage_operations):
        return Response({'detail': 'Not authorized to confirm OCR fields.'}, status=status.HTTP_403_FORBIDDEN)
    extraction = doc.latest_extraction
    if not extraction:
        return Response({'detail': 'No OCR extraction exists yet for this document.'}, status=status.HTTP_400_BAD_REQUEST)
    target_haji = doc.haji
    haji_id = request.data.get('haji_id')
    if haji_id:
        target_haji = get_object_or_404(Haji, pk=haji_id)
    action = str(request.data.get('action') or 'confirm').strip()
    submitted_values = request.data.get('values') or {}
    result = confirm_and_apply_extraction(
        doc,
        extraction,
        submitted_values,
        target_haji,
        request.user,
        action=action,
        request=request,
    )
    return Response(
        {
            'status': 'ok',
            'haji_id': target_haji.pk if target_haji else None,
            'result': result,
        }
    )


# ----------------------------------------------------------------------
# Model Agreements APIs
# ----------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([CanManageAgreements])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def agreement_list_create_api(request):
    if request.method == 'GET':
        qs = ModelAgreement.objects.select_related('haji', 'uploaded_by').all()
        q = (request.GET.get('q') or '').strip()
        status_filter = (request.GET.get('status') or '').strip()
        haji_id = request.GET.get('haji_id')
        if q:
            qs = qs.filter(
                Q(agreement_id__icontains=q)
                | Q(agreement_number__icontains=q)
                | Q(title__icontains=q)
                | Q(haji__full_name__icontains=q)
                | Q(haji_registration_number__icontains=q)
            )
        if status_filter:
            qs = qs.filter(status=status_filter)
        if haji_id:
            qs = qs.filter(haji_id=haji_id)
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response([serialize_agreement(a) for a in page])

    haji = get_object_or_404(Haji, pk=request.data.get('haji_id'))
    pdf_file = request.FILES.get('pdf_file')
    if not pdf_file:
        return Response({'detail': 'Agreement PDF file is required.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        mime_type = validate_uploaded_file(pdf_file)
        file_size = getattr(pdf_file, 'size', 0) or 0
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
    if mime_type != 'application/pdf':
        return Response({'detail': 'Only PDF files are allowed for Model Agreements.'}, status=status.HTTP_400_BAD_REQUEST)

    agr = ModelAgreement.objects.create(
        haji=haji,
        haji_registration_number=f'HAJ-{haji.serial_number:04d}',
        title=str(request.data.get('title') or f'Model Agreement - {haji.display_name}').strip()[:200],
        agreement_number=str(request.data.get('agreement_number') or f'AGR-{haji.serial_number:04d}').strip()[:80],
        agreement_date=parse_date(str(request.data.get('agreement_date') or '')) or timezone.localdate(),
        pdf_file=pdf_file,
        original_filename=pdf_file.name[:255],
        file_size=file_size,
        mime_type=mime_type,
        description=str(request.data.get('description') or '').strip(),
        status=str(request.data.get('status') or ModelAgreement.STATUS_UPLOADED),
        uploaded_by=request.user,
        updated_by=request.user,
    )
    ModelAgreementRevision.objects.create(
        agreement=agr,
        revision_number=1,
        action='UPLOADED',
        pdf_file=agr.pdf_file,
        original_filename=agr.original_filename,
        file_size=agr.file_size,
        notes='Initial upload from mobile app',
        performed_by=request.user,
    )
    dispatch_role_notification(
        event_type=MobileNotification.EVENT_AGREEMENT_UPLOADED,
        title='Model Agreement Uploaded',
        body=f'Agreement {agr.agreement_id} uploaded for {haji.display_name}.',
        deep_link=f'/agreements/{agr.pk}',
        haji_id=haji.pk,
        resource_type='agreement',
        resource_id=agr.pk,
        exclude_user_id=request.user.pk,
    )
    return Response(serialize_agreement(agr), status=status.HTTP_201_CREATED)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([CanManageAgreements])
def agreement_detail_api(request, pk: int):
    agr = get_object_or_404(ModelAgreement, pk=pk)
    if request.method == 'GET':
        data = serialize_agreement(agr)
        data['default_email_subject'] = default_agreement_email_subject()
        data['default_email_body'] = default_agreement_email_body()
        return Response(data)
    if request.method == 'DELETE':
        agr.is_deleted = True
        agr.deleted_at = timezone.now()
        agr.deleted_by = request.user
        agr.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by'])
        return Response(status=status.HTTP_204_NO_CONTENT)
    for f in ('title', 'agreement_number', 'description', 'status'):
        if f in request.data:
            setattr(agr, f, str(request.data.get(f) or '').strip())
    if 'agreement_date' in request.data and request.data.get('agreement_date'):
        parsed = parse_date(str(request.data['agreement_date']))
        if parsed:
            agr.agreement_date = parsed
    agr.updated_by = request.user
    agr.save()
    return Response(serialize_agreement(agr))


@api_view(['GET'])
@permission_classes([CanManageAgreements])
def agreement_pdf_api(request, pk: int):
    agr = get_object_or_404(ModelAgreement, pk=pk)
    if not agr.pdf_file:
        return Response({'detail': 'Agreement PDF file is missing.'}, status=status.HTTP_404_NOT_FOUND)
    resp = FileResponse(agr.pdf_file.open('rb'), content_type='application/pdf')
    disp = 'attachment' if request.GET.get('download') == '1' else 'inline'
    resp['Content-Disposition'] = f'{disp}; filename="{agr.original_filename or "agreement.pdf"}"'
    return resp


@api_view(['POST'])
@permission_classes([CanManageAgreements])
@parser_classes([MultiPartParser, FormParser])
def agreement_replace_pdf_api(request, pk: int):
    agr = get_object_or_404(ModelAgreement, pk=pk)
    pdf_file = request.FILES.get('pdf_file')
    if not pdf_file:
        return Response({'detail': 'Replacement PDF file is required.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        mime_type = validate_uploaded_file(pdf_file)
        file_size = getattr(pdf_file, 'size', 0) or 0
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
    if mime_type != 'application/pdf':
        return Response({'detail': 'Only PDF files are accepted.'}, status=status.HTTP_400_BAD_REQUEST)
    agr.pdf_file = pdf_file
    agr.original_filename = pdf_file.name[:255]
    agr.file_size = file_size
    agr.status = ModelAgreement.STATUS_REVISED
    agr.updated_by = request.user
    agr.save()
    next_rev = (agr.revisions.order_by('-revision_number').first().revision_number + 1) if agr.revisions.exists() else 1
    ModelAgreementRevision.objects.create(
        agreement=agr,
        revision_number=next_rev,
        action='REPLACED_PDF',
        pdf_file=agr.pdf_file,
        original_filename=agr.original_filename,
        file_size=agr.file_size,
        notes=str(request.data.get('notes') or 'Replaced via mobile app').strip(),
        performed_by=request.user,
    )
    return Response(serialize_agreement(agr))


@api_view(['POST'])
@permission_classes([CanManageAgreements])
def agreement_share_email_api(request, pk: int):
    if not request.user.can_share_agreements:
        return Response({'detail': 'Not authorized to share agreements via email.'}, status=status.HTTP_403_FORBIDDEN)
    agr = get_object_or_404(ModelAgreement, pk=pk)
    recipient = str(request.data.get('recipient_email') or agr.haji.email or '').strip()
    if not recipient:
        return Response({'detail': 'Recipient email address is required.'}, status=status.HTTP_400_BAD_REQUEST)
    cc_raw = request.data.get('cc') or []
    cc_list = [c.strip() for c in (cc_raw.split(',') if isinstance(cc_raw, str) else cc_raw) if c.strip()]
    subject = str(request.data.get('subject') or default_agreement_email_subject()).strip()
    body = str(request.data.get('message') or default_agreement_email_body()).strip()
    email_log = send_agreement_email(agr, recipient, cc_list, subject, body, request.user, request=request, sync=True)
    return Response({'id': email_log.pk, 'status': email_log.status, 'failure_reason': email_log.failure_reason})
