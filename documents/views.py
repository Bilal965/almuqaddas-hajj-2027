"""Authorized document upload, preview, download, deletion, and OCR processing endpoints."""
import hashlib
import mimetypes
import os
import uuid
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from audit.utils import log_audit_event
from documents.forms import DocumentOCRCenterUploadForm, HajiDocumentUploadForm
from documents.models import DocumentExtraction, DocumentFieldExtraction, HajiDocument
from documents.ocr.matching import find_matching_hajis
from documents.ocr.pipeline import check_ocr_duplicates
from documents.ocr.preprocessing import scan_file_safety
from documents.ocr.review_service import (
    DOCUMENT_FIELD_SPECS,
    build_review_rows,
    confirm_and_apply_extraction,
)
from documents.tasks import dispatch_document_ocr
from documents.validators import validate_uploaded_file
from hajis.models import Haji
from tenant_core.permissions import enforce_storage_quota
from tenant_core.state import get_current_tenant


def _safe_file_response(file_field, filename, content_type, as_attachment=False):
    if not file_field or not os.path.exists(file_field.path):
        raise Http404('Requested file does not exist.')
    response = FileResponse(open(file_field.path, 'rb'), content_type=content_type or 'application/octet-stream')
    disposition = 'attachment' if as_attachment else 'inline'
    safe_name = os.path.basename(filename or 'document').replace('"', '')
    response['Content-Disposition'] = f'{disposition}; filename="{safe_name}"'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store'
    return response


def _serialize_ocr_status(doc: HajiDocument, user) -> dict:
    can_sensitive = user.can_view_sensitive_identity
    latest = doc.latest_extraction
    ext_payload = None
    dup_warnings = {}
    match_payload = None

    if latest:
        merged_fields = latest.get_merged_fields(include_sensitive=can_sensitive)
        ext_payload = {
            'id': latest.pk,
            'detected_document_type': latest.detected_document_type,
            'provider_name': latest.provider_name,
            'fields': merged_fields,
            'confidence_data': latest.confidence_data or {},
            'full_extracted_address': latest.full_extracted_address or '',
            'verification_status': latest.verification_status,
            'verified_by': latest.verified_by.display_name if latest.verified_by_id else '',
            'verified_at': latest.verified_at.isoformat() if latest.verified_at else '',
        }
        if merged_fields:
            dup_warnings = check_ocr_duplicates(
                merged_fields,
                exclude_haji_id=doc.haji_id,
                country=merged_fields.get('country') or 'India',
                can_view_records=user.can_view_sensitive_identity,
            )
            match_payload = find_matching_hajis(merged_fields, current_haji=doc.haji)

    return {
        'ok': True,
        'doc_id': doc.pk,
        'haji_id': doc.haji_id,
        'draft_key': doc.draft_key,
        'document_type': doc.document_type,
        'document_type_label': doc.get_document_type_display(),
        'original_filename': doc.original_filename,
        'mime_type': doc.mime_type,
        'is_image': doc.is_image,
        'is_pdf': doc.is_pdf,
        'preview_url': reverse('documents:serve_document', kwargs={'doc_id': doc.pk}),
        'download_url': reverse('documents:serve_document', kwargs={'doc_id': doc.pk}) + '?download=1',
        'review_url': reverse('documents:ocr_review', kwargs={'doc_id': doc.pk}),
        'status_url': reverse('documents:ocr_status', kwargs={'doc_id': doc.pk}),
        'retry_url': reverse('documents:ocr_retry', kwargs={'doc_id': doc.pk}),
        'verify_url': reverse('documents:ocr_verify', kwargs={'doc_id': doc.pk}),
        'processing_status': doc.processing_status,
        'processing_status_label': doc.get_processing_status_display(),
        'ocr_status': doc.ocr_status,
        'ocr_status_label': doc.get_ocr_status_display(),
        'ocr_error': doc.ocr_error or '',
        'extraction': ext_payload,
        'duplicate_warnings': dup_warnings,
        'matching': match_payload,
    }


@login_required
def serve_haji_photo_view(request, haji_id):
    haji = get_object_or_404(Haji.all_objects, pk=haji_id)
    if not haji.photo:
        raise Http404('No photograph uploaded.')
    guessed_type, _ = mimetypes.guess_type(haji.photo.name)
    return _safe_file_response(
        haji.photo,
        f'haji_{haji.serial_number}_photo{os.path.splitext(haji.photo.name)[1]}',
        guessed_type or 'image/jpeg',
        as_attachment=False,
    )


@login_required
@xframe_options_sameorigin
def serve_document_view(request, doc_id):
    doc = get_object_or_404(HajiDocument.objects.select_related('haji'), pk=doc_id)
    if not request.user.can_access_document_type(doc.document_type):
        raise PermissionDenied('You are not authorized to access this sensitive document.')

    download = request.GET.get('download') == '1'
    owner_label = doc.haji.display_name if doc.haji_id else f'Draft ({doc.draft_key[:8]})'
    if download:
        log_audit_event(
            action='DOCUMENT_DOWNLOAD',
            model_name='HajiDocument',
            object_id=doc.pk,
            object_repr=f'{owner_label} - {doc.get_document_type_display()}',
            notes=f'Downloaded {doc.original_filename}',
            request=request,
        )
    return _safe_file_response(doc.file, doc.original_filename, doc.mime_type, as_attachment=download)


@login_required
@require_POST
def ocr_upload_view(request):
    """Upload a document to private tenant storage and trigger OCR extraction."""
    if not request.user.can_upload_identity_docs:
        return JsonResponse({'ok': False, 'error': 'You are not authorized to upload identity documents.'}, status=403)

    uploaded = request.FILES.get('file')
    if not uploaded:
        return JsonResponse({'ok': False, 'error': 'No document file was provided.'}, status=400)

    raw_type = (request.POST.get('document_type') or 'AUTO').strip().upper()
    auto_detect = raw_type == 'AUTO'
    doc_type = HajiDocument.TYPE_OTHER if auto_detect else raw_type
    valid_types = {c[0] for c in HajiDocument.DOCUMENT_TYPE_CHOICES}
    if doc_type not in valid_types:
        return JsonResponse({'ok': False, 'error': f'Unsupported document type "{doc_type}".'}, status=400)

    draft_key = (request.POST.get('draft_key') or '').strip() or uuid.uuid4().hex
    haji_obj = None
    haji_id = (request.POST.get('haji_id') or '').strip()
    if haji_id and haji_id.isdigit():
        haji_obj = get_object_or_404(Haji, pk=int(haji_id))

    try:
        mime_type = validate_uploaded_file(uploaded, image_only=False)
        uploaded.seek(0)
        raw_bytes = uploaded.read()
        uploaded.seek(0)
        scan_file_safety(raw_bytes, filename=uploaded.name)
        enforce_storage_quota(get_current_tenant(), incoming_bytes=uploaded.size)
    except ValidationError as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        return JsonResponse({'ok': False, 'error': msg}, status=400)

    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    # Reuse existing completed extraction if exact same file was just uploaded for this draft/Haji
    force_flag = request.POST.get('force') in ('1', 'true', 'yes')
    if not force_flag:
        existing_qs = HajiDocument.objects.filter(file_sha256=file_hash)
        if not auto_detect:
            existing_qs = existing_qs.filter(document_type=doc_type)
        if haji_obj:
            existing_qs = existing_qs.filter(haji=haji_obj)
        else:
            existing_qs = existing_qs.filter(draft_key=draft_key)
        existing_doc = existing_qs.order_by('-id').first()
        if existing_doc and existing_doc.ocr_status in (HajiDocument.OCR_COMPLETED, HajiDocument.OCR_NEEDS_REVIEW):
            return JsonResponse(_serialize_ocr_status(existing_doc, request.user))

    doc = HajiDocument.objects.create(
        haji=haji_obj,
        draft_key='' if haji_obj else draft_key,
        document_type=doc_type,
        file=uploaded,
        original_filename=os.path.basename(uploaded.name),
        mime_type=mime_type,
        file_size=uploaded.size,
        file_sha256=file_hash,
        processing_status=HajiDocument.PROC_UPLOADED,
        ocr_status=HajiDocument.OCR_PENDING,
        uploaded_by=request.user,
    )

    log_audit_event(
        action='DOCUMENT_UPLOAD',
        model_name='HajiDocument',
        object_id=doc.pk,
        object_repr=f'{doc}',
        notes=f'Uploaded {doc.original_filename} for OCR ({doc.file_size} bytes)',
        request=request,
    )

    sync_override = True if request.POST.get('sync') in ('1', 'true', 'yes') else None
    dispatch_document_ocr(doc.pk, force=force_flag, sync=sync_override, auto_detect=auto_detect)
    doc.refresh_from_db()
    return JsonResponse(_serialize_ocr_status(doc, request.user))


@login_required
def ocr_status_view(request, doc_id):
    """Return current OCR processing status, extracted fields, confidence scores, and duplicate warnings."""
    doc = get_object_or_404(HajiDocument.objects.select_related('haji'), pk=doc_id)
    if not request.user.can_access_document_type(doc.document_type):
        return JsonResponse({'ok': False, 'error': 'Permission denied.'}, status=403)
    return JsonResponse(_serialize_ocr_status(doc, request.user))


@login_required
@require_POST
def ocr_retry_view(request, doc_id):
    """Re-run OCR extraction safely while retaining extraction history."""
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    doc = get_object_or_404(HajiDocument, pk=doc_id)
    if not (request.user.can_upload_identity_docs or request.user.can_manage_operations) or not request.user.can_access_document_type(doc.document_type):
        if is_ajax:
            return JsonResponse({'ok': False, 'error': 'Permission denied.'}, status=403)
        raise PermissionDenied('Permission denied.')

    doc.processing_status = HajiDocument.PROC_UPLOADED
    doc.ocr_status = HajiDocument.OCR_PENDING
    doc.ocr_error = ''
    doc.save(update_fields=['processing_status', 'ocr_status', 'ocr_error'])

    sync_override = True if request.POST.get('sync') in ('1', 'true', 'yes') else None
    dispatch_document_ocr(doc.pk, force=True, sync=sync_override)
    doc.refresh_from_db()
    if request.POST.get('next') == 'review' and not is_ajax:
        messages.info(request, 'Re-ran OCR extraction. Please review extracted fields.')
        return redirect('documents:ocr_review', doc_id=doc.pk)
    return JsonResponse(_serialize_ocr_status(doc, request.user))


@login_required
@require_POST
def ocr_verify_view(request, doc_id):
    """Record explicit staff verification for the active DocumentExtraction without mutating history."""
    if not request.user.can_upload_identity_docs:
        return JsonResponse({'ok': False, 'error': 'Permission denied.'}, status=403)
    doc = get_object_or_404(HajiDocument, pk=doc_id)
    latest = doc.latest_extraction
    if not latest:
        return JsonResponse({'ok': False, 'error': 'No OCR extraction exists yet to verify.'}, status=400)

    latest.verification_status = DocumentExtraction.VERIFY_VERIFIED
    latest.verified_by = request.user
    latest.verified_at = timezone.now()
    conf = dict(latest.confidence_data or {})
    for k, meta in conf.items():
        if isinstance(meta, dict):
            meta['status'] = 'GREEN'
            meta['verified_by'] = request.user.display_name
            meta['verified_at'] = latest.verified_at.isoformat()
    latest.confidence_data = conf
    latest.save(update_fields=['verification_status', 'verified_by', 'verified_at', 'confidence_data', 'updated_at'])

    doc.processing_status = HajiDocument.PROC_COMPLETED
    doc.ocr_status = HajiDocument.OCR_COMPLETED
    doc.save(update_fields=['processing_status', 'ocr_status'])

    log_audit_event(
        action='UPDATE',
        model_name='DocumentExtraction',
        object_id=latest.pk,
        object_repr=str(latest),
        notes=f'Verified OCR extraction for doc_id={doc.pk}',
        request=request,
    )
    return JsonResponse(_serialize_ocr_status(doc, request.user))


@login_required
@require_POST
def upload_document_view(request, haji_id):
    haji = get_object_or_404(Haji, pk=haji_id)
    form = HajiDocumentUploadForm(request.POST, request.FILES)
    if form.is_valid():
        doc_type = form.cleaned_data['document_type']
        if doc_type == HajiDocument.TYPE_PAYMENT_RECEIPT:
            if not (request.user.can_manage_payments or request.user.can_upload_identity_docs):
                raise PermissionDenied('You are not authorized to upload payment receipts.')
        elif doc_type in (
            HajiDocument.TYPE_VACCINATION,
            HajiDocument.TYPE_VISA,
            HajiDocument.TYPE_FLIGHT_TICKET,
            HajiDocument.TYPE_INSURANCE,
        ):
            if not (request.user.can_manage_operations or request.user.can_upload_identity_docs):
                raise PermissionDenied('You are not authorized to upload travel/operational documents.')
        elif not request.user.can_upload_identity_docs:
            raise PermissionDenied('Accounts staff cannot upload or modify identity documents.')

        uploaded = form.cleaned_data['file']
        try:
            uploaded.seek(0)
            raw_bytes = uploaded.read()
            uploaded.seek(0)
            scan_file_safety(raw_bytes, filename=uploaded.name)
            enforce_storage_quota(get_current_tenant(), incoming_bytes=uploaded.size)
        except ValidationError as exc:
            messages.error(request, exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc))
            return redirect('hajis:detail', pk=haji.pk)

        doc = form.save(commit=False)
        doc.haji = haji
        doc.original_filename = os.path.basename(uploaded.name)
        doc.mime_type = form.cleaned_data.get('verified_mime_type', 'application/octet-stream')
        doc.file_size = uploaded.size
        doc.file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        doc.uploaded_by = request.user
        doc.save()

        if doc.document_type == HajiDocument.TYPE_PHOTO and not haji.photo:
            uploaded.seek(0)
            haji.photo.save(doc.original_filename, uploaded, save=True)

        if doc.document_type in HajiDocument.OCR_DOCUMENT_TYPES:
            dispatch_document_ocr(doc.pk)

        log_audit_event(
            action='DOCUMENT_UPLOAD',
            model_name='HajiDocument',
            object_id=doc.pk,
            object_repr=f'{haji.display_name} - {doc.get_document_type_display()}',
            notes=f'Uploaded {doc.original_filename} ({doc.file_size} bytes)',
            request=request,
        )
        if doc.document_type in HajiDocument.OCR_DOCUMENT_TYPES:
            messages.success(
                request,
                f'{doc.get_document_type_display()} uploaded and queued for OCR. Open "Review OCR" to verify and apply extracted fields.',
            )
        else:
            messages.success(request, f'{doc.get_document_type_display()} uploaded successfully.')
    else:
        for err_list in form.errors.values():
            for err in err_list:
                messages.error(request, err)

    return redirect('hajis:detail', pk=haji.pk)


@login_required
def ocr_center_view(request):
    """Dedicated OCR Upload & Auto-Detection workspace with Smart Haji Matching."""
    if not (request.user.can_upload_identity_docs or request.user.can_manage_operations):
        raise PermissionDenied('You are not authorized to access Document OCR extraction.')

    initial = {}
    haji_param = (request.GET.get('haji') or '').strip()
    if haji_param.isdigit():
        initial['haji'] = int(haji_param)

    if request.method == 'POST':
        form = DocumentOCRCenterUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded = form.cleaned_data['file']
            raw_type = form.cleaned_data['document_type']
            auto_detect = raw_type == 'AUTO'
            doc_type = HajiDocument.TYPE_OTHER if auto_detect else raw_type
            selected_haji = form.cleaned_data.get('haji')

            if not auto_detect and not request.user.can_access_document_type(doc_type):
                raise PermissionDenied('You are not authorized to upload this document type.')

            try:
                uploaded.seek(0)
                raw_bytes = uploaded.read()
                uploaded.seek(0)
                scan_file_safety(raw_bytes, filename=uploaded.name)
                enforce_storage_quota(get_current_tenant(), incoming_bytes=uploaded.size)
            except ValidationError as exc:
                messages.error(request, exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc))
                return redirect('documents:ocr_center')

            file_hash = hashlib.sha256(raw_bytes).hexdigest()
            existing_qs = HajiDocument.objects.filter(file_sha256=file_hash)
            if selected_haji:
                existing_qs = existing_qs.filter(haji=selected_haji)
            if not auto_detect:
                existing_qs = existing_qs.filter(document_type=doc_type)
            existing_doc = existing_qs.order_by('-id').first()
            if existing_doc and existing_doc.ocr_status in (HajiDocument.OCR_COMPLETED, HajiDocument.OCR_NEEDS_REVIEW):
                messages.info(request, 'Reused existing OCR extraction for unchanged document.')
                return redirect('documents:ocr_review', doc_id=existing_doc.pk)

            doc = HajiDocument.objects.create(
                haji=selected_haji,
                draft_key='' if selected_haji else f'ocr-{uuid.uuid4().hex[:16]}',
                document_type=doc_type,
                title=(form.cleaned_data.get('title') or '').strip(),
                file=uploaded,
                original_filename=os.path.basename(uploaded.name),
                mime_type=form.cleaned_data.get('verified_mime_type', 'application/octet-stream'),
                file_size=uploaded.size,
                file_sha256=file_hash,
                processing_status=HajiDocument.PROC_UPLOADED,
                ocr_status=HajiDocument.OCR_PENDING,
                uploaded_by=request.user,
            )
            log_audit_event(
                action='DOCUMENT_UPLOAD',
                model_name='HajiDocument',
                object_id=doc.pk,
                object_repr=f'{doc}',
                notes=f'Uploaded {doc.original_filename} via OCR Center',
                request=request,
            )
            sync_mode = True if request.POST.get('sync') in ('1', 'true', 'yes') else None
            dispatch_document_ocr(doc.pk, force=False, sync=sync_mode, auto_detect=auto_detect)
            return redirect('documents:ocr_review', doc_id=doc.pk)
    else:
        form = DocumentOCRCenterUploadForm(initial=initial)

    recent_docs = HajiDocument.objects.select_related('haji', 'uploaded_by').filter(
        Q(document_type__in=HajiDocument.OCR_DOCUMENT_TYPES) | Q(extractions__isnull=False)
    ).distinct().order_by('-uploaded_at', '-id')[:12]

    return render(
        request,
        'tenant/documents/ocr_center.html',
        {
            'active_nav': 'ocr_center',
            'form': form,
            'recent_docs': recent_docs,
        },
    )


@login_required
def ocr_review_view(request, doc_id):
    """Interactive OCR Review & Confirmation screen with Smart Haji Matching and conflict highlighting."""
    doc = get_object_or_404(HajiDocument.objects.select_related('haji', 'uploaded_by'), pk=doc_id)
    if not (request.user.can_upload_identity_docs or request.user.can_manage_operations):
        raise PermissionDenied('You are not authorized to review OCR extractions.')
    if not request.user.can_access_document_type(doc.document_type):
        raise PermissionDenied('You are not authorized to access this sensitive document.')

    latest = doc.latest_extraction
    can_sensitive = request.user.can_view_sensitive_identity
    merged_fields = latest.get_merged_fields(include_sensitive=can_sensitive) if latest else {}

    matching = find_matching_hajis(merged_fields, current_haji=doc.haji) if merged_fields else {
        'candidates': [],
        'proposed_haji_id': doc.haji_id,
        'is_uncertain': not bool(doc.haji_id),
        'message': 'Select the Haji profile to attach this document.',
    }

    # Resolve currently previewed Haji (attached Haji, POST choice, or unique proposed match)
    selected_haji = doc.haji
    if not selected_haji and request.method == 'POST' and (request.POST.get('selected_haji_id') or '').isdigit():
        selected_haji = Haji.objects.filter(pk=int(request.POST['selected_haji_id'])).first()
    elif not selected_haji and not matching.get('is_uncertain') and matching.get('proposed_haji_id'):
        selected_haji = Haji.objects.filter(pk=matching['proposed_haji_id']).first()

    if request.method == 'POST':
        action = (request.POST.get('action') or 'confirm').strip().lower()

        if action == 'reextract':
            new_type = (request.POST.get('override_document_type') or doc.document_type).strip().upper()
            valid_ocr = {c[0] for c in HajiDocument.DOCUMENT_TYPE_CHOICES if c[0] in HajiDocument.OCR_DOCUMENT_TYPES}
            if new_type in valid_ocr:
                if not request.user.can_access_document_type(new_type):
                    raise PermissionDenied('You are not authorized for the selected document type.')
                doc.document_type = new_type
            doc.processing_status = HajiDocument.PROC_UPLOADED
            doc.ocr_status = HajiDocument.OCR_PENDING
            doc.ocr_error = ''
            doc.save(update_fields=['document_type', 'processing_status', 'ocr_status', 'ocr_error'])
            dispatch_document_ocr(doc.pk, force=True, sync=True, auto_detect=False)
            messages.info(request, f'Re-ran OCR using "{doc.get_document_type_display()}".')
            return redirect('documents:ocr_review', doc_id=doc.pk)

        if action == 'reject':
            if latest:
                confirm_and_apply_extraction(doc, latest, {}, doc.haji, request.user, action='reject', request=request)
                messages.warning(request, 'OCR extraction rejected. No Haji fields were modified.')
            return redirect('documents:ocr_history')

        if action == 'confirm':
            raw_haji_choice = (request.POST.get('selected_haji_id') or '').strip()
            target_haji = None
            if raw_haji_choice.isdigit():
                target_haji = get_object_or_404(Haji, pk=int(raw_haji_choice))
            elif doc.haji:
                target_haji = doc.haji

            if not target_haji and request.POST.get('require_haji_attach') == '1':
                messages.error(request, 'Please select the matching Haji profile before saving.')
                return redirect('documents:ocr_review', doc_id=doc.pk)

            submitted_data = {
                fname: request.POST.get(f'field_{fname}', '')
                for fname, _, _ in DOCUMENT_FIELD_SPECS.get(doc.document_type, [])
            }
            if latest:
                res = confirm_and_apply_extraction(
                    doc,
                    latest,
                    submitted_data,
                    target_haji,
                    request.user,
                    action='confirm',
                    request=request,
                )
                msg = (
                    'Confirmed & saved with manual corrections.'
                    if res.get('corrected')
                    else 'Confirmed & saved extracted fields.'
                )
                messages.success(request, msg)
            if target_haji:
                return redirect('hajis:detail', pk=target_haji.pk)
            return redirect('documents:ocr_history')

    review_rows = build_review_rows(doc, latest, target_haji=selected_haji, can_view_sensitive=can_sensitive)
    dup_warnings = (
        check_ocr_duplicates(
            merged_fields,
            exclude_haji_id=selected_haji.pk if selected_haji else doc.haji_id,
            country=merged_fields.get('country') or 'India',
            can_view_records=can_sensitive,
        )
        if merged_fields
        else {}
    )
    all_hajis = Haji.objects.order_by('-serial_number')[:500]
    history_items = doc.extractions.select_related('verified_by').order_by('-created_at', '-id')
    ocr_type_choices = [
        (code, label)
        for code, label in HajiDocument.DOCUMENT_TYPE_CHOICES
        if code in HajiDocument.OCR_DOCUMENT_TYPES and code not in (HajiDocument.TYPE_PASSPORT, HajiDocument.TYPE_AADHAAR)
    ]

    return render(
        request,
        'tenant/documents/ocr_review.html',
        {
            'active_nav': 'ocr_center',
            'doc': doc,
            'extraction': latest,
            'review_rows': review_rows,
            'matching': matching,
            'selected_haji': selected_haji,
            'all_hajis': all_hajis,
            'dup_warnings': dup_warnings,
            'history_items': history_items,
            'ocr_type_choices': ocr_type_choices,
            'can_sensitive': can_sensitive,
            'preview_url': reverse('documents:serve_document', kwargs={'doc_id': doc.pk}),
            'download_url': reverse('documents:serve_document', kwargs={'doc_id': doc.pk}) + '?download=1',
            'status_url': reverse('documents:ocr_status', kwargs={'doc_id': doc.pk}),
        },
    )


@login_required
def ocr_history_view(request):
    """Filterable OCR document processing and verification audit table."""
    if not (request.user.can_upload_identity_docs or request.user.can_manage_operations):
        raise PermissionDenied('You are not authorized to view OCR processing history.')

    docs_qs = (
        HajiDocument.objects.select_related('haji', 'uploaded_by')
        .prefetch_related('extractions')
        .filter(Q(document_type__in=HajiDocument.OCR_DOCUMENT_TYPES) | Q(extractions__isnull=False))
        .distinct()
        .order_by('-uploaded_at', '-id')
    )

    q = (request.GET.get('q') or '').strip()
    doc_type_filter = (request.GET.get('doc_type') or '').strip()
    status_filter = (request.GET.get('status') or '').strip()

    if q:
        docs_qs = docs_qs.filter(
            Q(original_filename__icontains=q)
            | Q(haji__full_name__icontains=q)
            | Q(haji__surname__icontains=q)
        )
    if doc_type_filter:
        docs_qs = docs_qs.filter(document_type=doc_type_filter)
    if status_filter:
        docs_qs = docs_qs.filter(ocr_status=status_filter)

    rows = []
    for doc in docs_qs[:150]:
        if not request.user.can_access_document_type(doc.document_type):
            continue
        ext = doc.latest_extraction
        # Always use masked summary in processing history logs
        masked_summary = []
        if ext and ext.extracted_data:
            for k, v in list(ext.extracted_data.items())[:5]:
                if k == 'segments_json' or not v:
                    continue
                masked_summary.append(f'{k.replace("_", " ").title()}: {str(v)[:36]}')
        rows.append({
            'doc': doc,
            'extraction': ext,
            'summary_items': masked_summary,
        })

    return render(
        request,
        'tenant/documents/ocr_history.html',
        {
            'active_nav': 'ocr_history',
            'rows': rows,
            'q': q,
            'doc_type_filter': doc_type_filter,
            'status_filter': status_filter,
            'doc_type_choices': [
                c for c in HajiDocument.DOCUMENT_TYPE_CHOICES if c[0] in HajiDocument.OCR_DOCUMENT_TYPES
            ],
            'status_choices': HajiDocument.OCR_STATUS_CHOICES,
        },
    )


@login_required
@require_POST
def delete_document_view(request, doc_id):
    doc = get_object_or_404(HajiDocument.objects.select_related('haji'), pk=doc_id)
    haji_pk = doc.haji_id
    if doc.document_type == HajiDocument.TYPE_PAYMENT_RECEIPT:
        if not (request.user.can_manage_payments or request.user.can_manage_hajis):
            raise PermissionDenied('You do not have permission to delete this document.')
    elif not request.user.can_manage_hajis:
        raise PermissionDenied('You do not have permission to delete identity documents.')

    owner_label = doc.haji.display_name if doc.haji_id else f'Draft ({doc.draft_key[:8]})'
    repr_str = f'{owner_label} - {doc.get_document_type_display()} ({doc.original_filename})'
    if doc.file:
        doc.file.delete(save=False)
    doc.delete()
    log_audit_event(
        action='DOCUMENT_DELETE',
        model_name='HajiDocument',
        object_id=doc_id,
        object_repr=repr_str,
        request=request,
    )
    if not haji_pk:
        return JsonResponse({'ok': True})
    messages.success(request, 'Document deleted successfully.')
    return redirect('hajis:detail', pk=haji_pk)
