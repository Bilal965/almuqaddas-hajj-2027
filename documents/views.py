"""Authorized document upload, preview, download, and deletion views."""
import mimetypes
import os
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from audit.utils import log_audit_event
from documents.forms import HajiDocumentUploadForm
from documents.models import HajiDocument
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
def serve_document_view(request, doc_id):
    doc = get_object_or_404(HajiDocument.objects.select_related('haji'), pk=doc_id)
    if not request.user.can_access_document_type(doc.document_type):
        raise PermissionDenied('You are not authorized to access this sensitive document.')

    download = request.GET.get('download') == '1'
    if download:
        log_audit_event(
            action='DOCUMENT_DOWNLOAD',
            model_name='HajiDocument',
            object_id=doc.pk,
            object_repr=f'{doc.haji.display_name} - {doc.get_document_type_display()}',
            notes=f'Downloaded {doc.original_filename}',
            request=request,
        )
    return _safe_file_response(doc.file, doc.original_filename, doc.mime_type, as_attachment=download)


@login_required
@require_POST
def upload_document_view(request, haji_id):
    haji = get_object_or_404(Haji, pk=haji_id)
    form = HajiDocumentUploadForm(request.POST, request.FILES)
    if form.is_valid():
        doc_type = form.cleaned_data['document_type']
        # Enforce backend authorization per document type
        if doc_type == HajiDocument.TYPE_PAYMENT_RECEIPT:
            if not (request.user.can_manage_payments or request.user.can_upload_identity_docs):
                raise PermissionDenied('You are not authorized to upload payment receipts.')
        elif doc_type == HajiDocument.TYPE_VACCINATION:
            if not request.user.can_manage_operations:
                raise PermissionDenied('You are not authorized to upload vaccination certificates.')
        elif not request.user.can_upload_identity_docs:
            raise PermissionDenied('Accounts staff cannot upload or modify identity documents.')

        uploaded = form.cleaned_data['file']
        try:
            enforce_storage_quota(get_current_tenant(), incoming_bytes=uploaded.size)
        except ValidationError as exc:
            messages.error(request, exc.message if hasattr(exc, 'message') else str(exc))
            return redirect('hajis:detail', pk=haji.pk)

        doc = form.save(commit=False)
        doc.haji = haji
        doc.original_filename = os.path.basename(uploaded.name)
        doc.mime_type = form.cleaned_data.get('verified_mime_type', 'application/octet-stream')
        doc.file_size = uploaded.size
        doc.uploaded_by = request.user
        doc.save()

        # If photograph uploaded here and Haji has no primary photo yet, attach it too
        if doc.document_type == HajiDocument.TYPE_PHOTO and not haji.photo:
            uploaded.seek(0)
            haji.photo.save(doc.original_filename, uploaded, save=True)

        log_audit_event(
            action='DOCUMENT_UPLOAD',
            model_name='HajiDocument',
            object_id=doc.pk,
            object_repr=f'{haji.display_name} - {doc.get_document_type_display()}',
            notes=f'Uploaded {doc.original_filename} ({doc.file_size} bytes)',
            request=request,
        )
        messages.success(request, f'{doc.get_document_type_display()} uploaded successfully.')
    else:
        for err_list in form.errors.values():
            for err in err_list:
                messages.error(request, err)

    return redirect('hajis:detail', pk=haji.pk)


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

    repr_str = f'{doc.haji.display_name} - {doc.get_document_type_display()} ({doc.original_filename})'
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
    messages.success(request, 'Document deleted successfully.')
    return redirect('hajis:detail', pk=haji_pk)
