import os
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin

from accounts.permissions import permission_check
from audit.utils import log_audit_event
from hajis.models import Haji
from reports.exports import build_excel_response, build_pdf_response
from reports.pdf_documents import build_agreement_summary_pdf_bytes
from tenant_core.permissions import enforce_storage_quota, enforce_subscription_writable
from tenant_core.state import get_current_tenant

from .forms import AgreementReplacePdfForm, AgreementShareEmailForm, ModelAgreementForm
from .models import ModelAgreement, ModelAgreementEmailLog, ModelAgreementRevision
from .services import (
    default_agreement_email_body,
    default_agreement_email_subject,
    send_agreement_email,
)


def _filtered_agreements_qs(request):
    q = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    agr_from = request.GET.get('agreement_from', '').strip()
    agr_to = request.GET.get('agreement_to', '').strip()
    up_from = request.GET.get('uploaded_from', '').strip()
    up_to = request.GET.get('uploaded_to', '').strip()
    haji_id = request.GET.get('haji', '').strip()

    qs = ModelAgreement.objects.select_related('haji', 'uploaded_by', 'updated_by').filter(haji__is_deleted=False)
    if q:
        qs = qs.filter(
            Q(agreement_id__icontains=q)
            | Q(agreement_number__icontains=q)
            | Q(title__icontains=q)
            | Q(haji__full_name__icontains=q)
            | Q(haji__surname__icontains=q)
            | Q(haji_registration_number__icontains=q)
        )
    if status:
        qs = qs.filter(status=status)
    if agr_from:
        qs = qs.filter(agreement_date__gte=agr_from)
    if agr_to:
        qs = qs.filter(agreement_date__lte=agr_to)
    if up_from:
        qs = qs.filter(created_at__date__gte=up_from)
    if up_to:
        qs = qs.filter(created_at__date__lte=up_to)
    if haji_id and haji_id.isdigit():
        qs = qs.filter(haji_id=int(haji_id))

    filters = {
        'q': q,
        'status': status,
        'agreement_from': agr_from,
        'agreement_to': agr_to,
        'uploaded_from': up_from,
        'uploaded_to': up_to,
        'haji': haji_id,
    }
    return qs.order_by('-created_at', '-id'), filters


@permission_check(lambda u: u.can_view_agreements, 'You do not have permission to view Model Agreements.')
def agreement_list_view(request):
    qs, filters = _filtered_agreements_qs(request)
    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    stats = {
        'total': ModelAgreement.objects.filter(haji__is_deleted=False).count(),
        'uploaded': ModelAgreement.objects.filter(haji__is_deleted=False, status=ModelAgreement.STATUS_UPLOADED).count(),
        'draft': ModelAgreement.objects.filter(haji__is_deleted=False, status=ModelAgreement.STATUS_DRAFT).count(),
        'shared': ModelAgreement.objects.filter(haji__is_deleted=False, status=ModelAgreement.STATUS_SHARED).count(),
        'revised': ModelAgreement.objects.filter(haji__is_deleted=False, status=ModelAgreement.STATUS_REVISED).count(),
        'archived': ModelAgreement.objects.filter(haji__is_deleted=False, status=ModelAgreement.STATUS_ARCHIVED).count(),
    }

    return render(
        request,
        'agreements/agreement_list.html',
        {
            'page_obj': page_obj,
            'filters': filters,
            'stats': stats,
            'status_choices': ModelAgreement.STATUS_CHOICES,
            'active_nav': 'agreements',
        },
    )


@permission_check(lambda u: u.can_manage_agreements, 'You do not have permission to upload Model Agreements.')
def agreement_upload_view(request):
    company = get_current_tenant()
    if request.method == 'POST' and company is not None:
        enforce_subscription_writable(company)

    initial = {}
    haji_param = request.GET.get('haji', '').strip()
    if haji_param.isdigit():
        h = Haji.objects.filter(pk=int(haji_param)).first()
        if h:
            initial['haji'] = h.pk

    form = ModelAgreementForm(request.POST or None, request.FILES or None, is_create=True, initial=initial)
    if request.method == 'POST' and form.is_valid():
        uploaded = form.cleaned_data['pdf_file']
        if company is not None and uploaded:
            enforce_storage_quota(company, incoming_bytes=uploaded.size)

        agr = form.save(commit=False)
        agr.haji_registration_number = agr.haji.formatted_serial
        agr.original_filename = os.path.basename(uploaded.name)
        agr.file_size = uploaded.size
        agr.mime_type = 'application/pdf'
        agr.uploaded_by = request.user
        agr.updated_by = request.user
        agr.save()

        # Store snapshot inside revision log v1
        uploaded.seek(0)
        ModelAgreementRevision.objects.create(
            agreement=agr,
            revision_number=1,
            action='UPLOADED',
            pdf_file=uploaded,
            original_filename=agr.original_filename,
            file_size=agr.file_size,
            notes='Initial Model Agreement PDF upload.',
            performed_by=request.user,
        )

        log_audit_event(
            action='AGREEMENT_UPLOAD',
            model_name='ModelAgreement',
            object_id=agr.pk,
            object_repr=agr.agreement_id,
            notes=f'Uploaded "{agr.original_filename}" for Haji {agr.haji.formatted_serial}.',
            request=request,
        )
        messages.success(request, f'Model Agreement {agr.agreement_id} uploaded successfully.')
        return redirect('agreements:detail', pk=agr.pk)

    return render(
        request,
        'agreements/agreement_form.html',
        {
            'form': form,
            'page_title': 'Upload Model Agreement PDF',
            'is_edit': False,
            'active_nav': 'agreements',
        },
    )


@permission_check(lambda u: u.can_view_agreements, 'You do not have permission to view Model Agreements.')
def agreement_detail_view(request, pk: int):
    agr = get_object_or_404(
        ModelAgreement.objects.select_related('haji', 'uploaded_by', 'updated_by'),
        pk=pk,
        haji__is_deleted=False,
    )
    revisions = agr.revisions.select_related('performed_by')
    email_logs = agr.email_logs.select_related('sent_by')
    share_form = AgreementShareEmailForm(initial={
        'recipient_email': agr.haji.email or '',
        'subject': default_agreement_email_subject(),
        'message_body': default_agreement_email_body(),
    })
    return render(
        request,
        'agreements/agreement_detail.html',
        {
            'agreement': agr,
            'revisions': revisions,
            'email_logs': email_logs,
            'share_form': share_form,
            'active_nav': 'agreements',
        },
    )


@permission_check(lambda u: u.can_view_agreements, 'You do not have permission to preview Model Agreements.')
def agreement_preview_view(request, pk: int):
    agr = get_object_or_404(ModelAgreement.objects.select_related('haji'), pk=pk, haji__is_deleted=False)
    from django.urls import reverse
    pdf_url = reverse('agreements:file', kwargs={'pk': agr.pk})
    download_url = f'{pdf_url}?download=1'
    back_url = reverse('agreements:detail', kwargs={'pk': agr.pk})
    return render(
        request,
        'shared/pdf_viewer.html',
        {
            'doc_title': f'{agr.agreement_id} — {agr.title}',
            'doc_subtitle': f'{agr.haji.display_name} ({agr.haji_registration_number}) | Agreement #{agr.agreement_number}',
            'pdf_url': pdf_url,
            'download_url': download_url,
            'back_url': back_url,
            'agreement': agr,
            'active_nav': 'agreements',
        },
    )


@permission_check(lambda u: u.can_view_agreements, 'You do not have permission to access Model Agreement files.')
@xframe_options_sameorigin
def agreement_file_view(request, pk: int):
    agr = get_object_or_404(ModelAgreement.objects.select_related('haji'), pk=pk, haji__is_deleted=False)
    if not agr.pdf_file or not os.path.exists(agr.pdf_file.path):
        raise Http404('Model Agreement PDF file not found on disk.')

    download = request.GET.get('download') == '1'
    disposition = 'attachment' if download else 'inline'
    safe_name = os.path.basename(agr.original_filename or f'{agr.agreement_id}.pdf').replace('"', '')
    if download:
        log_audit_event(
            action='AGREEMENT_DOWNLOAD',
            model_name='ModelAgreement',
            object_id=agr.pk,
            object_repr=agr.agreement_id,
            notes=f'Downloaded "{safe_name}".',
            request=request,
        )

    resp = FileResponse(open(agr.pdf_file.path, 'rb'), content_type='application/pdf')
    resp['Content-Disposition'] = f'{disposition}; filename="{safe_name}"'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@permission_check(lambda u: u.can_view_agreements, 'You do not have permission to view Model Agreement summaries.')
@xframe_options_sameorigin
def agreement_summary_pdf_view(request, pk: int):
    agr = get_object_or_404(ModelAgreement.objects.select_related('haji'), pk=pk, haji__is_deleted=False)
    pdf_bytes = build_agreement_summary_pdf_bytes(agr, request.user)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{agr.agreement_id}_Summary.pdf"'
    return resp


@permission_check(lambda u: u.can_manage_agreements, 'You do not have permission to edit Model Agreements.')
def agreement_edit_view(request, pk: int):
    agr = get_object_or_404(ModelAgreement, pk=pk, haji__is_deleted=False)
    company = get_current_tenant()
    if request.method == 'POST' and company is not None:
        enforce_subscription_writable(company)

    form = ModelAgreementForm(request.POST or None, request.FILES or None, instance=agr, is_create=False)
    if request.method == 'POST' and form.is_valid():
        new_pdf = form.cleaned_data.get('pdf_file')
        if new_pdf and hasattr(new_pdf, 'read') and company is not None:
            enforce_storage_quota(company, incoming_bytes=new_pdf.size)

        updated = form.save(commit=False)
        updated.haji_registration_number = updated.haji.formatted_serial
        updated.updated_by = request.user
        action_name = 'EDITED'
        if new_pdf and hasattr(new_pdf, 'read'):
            updated.original_filename = os.path.basename(new_pdf.name)
            updated.file_size = new_pdf.size
            updated.mime_type = 'application/pdf'
            if updated.status == ModelAgreement.STATUS_UPLOADED or updated.status == ModelAgreement.STATUS_SHARED:
                updated.status = ModelAgreement.STATUS_REVISED
            action_name = 'REPLACED_PDF'
        updated.save()

        next_rev = (agr.revisions.first().revision_number + 1) if agr.revisions.exists() else 1
        rev_kwargs = {
            'agreement': updated,
            'revision_number': next_rev,
            'action': action_name,
            'original_filename': updated.original_filename,
            'file_size': updated.file_size,
            'notes': f'Agreement updated (status: {updated.status}).',
            'performed_by': request.user,
        }
        if new_pdf and hasattr(new_pdf, 'read'):
            new_pdf.seek(0)
            rev_kwargs['pdf_file'] = new_pdf
        ModelAgreementRevision.objects.create(**rev_kwargs)

        log_audit_event(
            action='AGREEMENT_EDIT' if action_name == 'EDITED' else 'AGREEMENT_REPLACE_PDF',
            model_name='ModelAgreement',
            object_id=updated.pk,
            object_repr=updated.agreement_id,
            notes=f'Updated {updated.agreement_id} (status: {updated.status}).',
            request=request,
        )
        messages.success(request, f'Model Agreement {updated.agreement_id} updated.')
        return redirect('agreements:detail', pk=updated.pk)

    return render(
        request,
        'agreements/agreement_form.html',
        {
            'form': form,
            'agreement': agr,
            'page_title': f'Edit Model Agreement {agr.agreement_id}',
            'is_edit': True,
            'active_nav': 'agreements',
        },
    )


@permission_check(lambda u: u.can_manage_agreements, 'You do not have permission to replace Model Agreement PDFs.')
def agreement_replace_pdf_view(request, pk: int):
    agr = get_object_or_404(ModelAgreement, pk=pk, haji__is_deleted=False)
    company = get_current_tenant()
    if request.method == 'POST' and company is not None:
        enforce_subscription_writable(company)

    form = AgreementReplacePdfForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        new_pdf = form.cleaned_data['pdf_file']
        notes = (form.cleaned_data.get('revision_notes') or '').strip()
        if company is not None:
            enforce_storage_quota(company, incoming_bytes=new_pdf.size)

        agr.pdf_file = new_pdf
        agr.original_filename = os.path.basename(new_pdf.name)
        agr.file_size = new_pdf.size
        agr.mime_type = 'application/pdf'
        agr.status = ModelAgreement.STATUS_REVISED
        agr.updated_by = request.user
        agr.save()

        next_rev = (agr.revisions.first().revision_number + 1) if agr.revisions.exists() else 1
        new_pdf.seek(0)
        ModelAgreementRevision.objects.create(
            agreement=agr,
            revision_number=next_rev,
            action='REPLACED_PDF',
            pdf_file=new_pdf,
            original_filename=agr.original_filename,
            file_size=agr.file_size,
            notes=notes or 'Replaced existing PDF with revised agreement PDF.',
            performed_by=request.user,
        )

        log_audit_event(
            action='AGREEMENT_REPLACE_PDF',
            model_name='ModelAgreement',
            object_id=agr.pk,
            object_repr=agr.agreement_id,
            notes=f'Replaced PDF with "{agr.original_filename}". {notes}',
            request=request,
        )
        messages.success(request, f'Revised PDF uploaded for {agr.agreement_id} (status marked Revised).')
        return redirect('agreements:detail', pk=agr.pk)

    return render(
        request,
        'agreements/agreement_replace.html',
        {
            'form': form,
            'agreement': agr,
            'active_nav': 'agreements',
        },
    )


@permission_check(lambda u: u.can_delete_agreements, 'Only Company Admin or Manager can delete Model Agreements.')
def agreement_delete_view(request, pk: int):
    agr = get_object_or_404(ModelAgreement, pk=pk, haji__is_deleted=False)
    if request.method == 'POST':
        company = get_current_tenant()
        if company is not None:
            enforce_subscription_writable(company)
        agr.is_deleted = True
        agr.deleted_at = timezone.now()
        agr.deleted_by = request.user
        agr.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by', 'updated_at'])

        log_audit_event(
            action='AGREEMENT_DELETE',
            model_name='ModelAgreement',
            object_id=agr.pk,
            object_repr=agr.agreement_id,
            notes=f'Deleted agreement {agr.agreement_id} ({agr.agreement_number}).',
            request=request,
        )
        messages.success(request, f'Model Agreement {agr.agreement_id} deleted.')
        return redirect('agreements:list')

    return render(
        request,
        'agreements/agreement_delete_confirm.html',
        {'agreement': agr, 'active_nav': 'agreements'},
    )


@permission_check(lambda u: u.can_share_agreements, 'You do not have permission to share Model Agreements via Email.')
def agreement_share_email_view(request, pk: int):
    agr = get_object_or_404(ModelAgreement.objects.select_related('haji'), pk=pk, haji__is_deleted=False)
    initial = {
        'recipient_email': agr.haji.email or '',
        'subject': default_agreement_email_subject(),
        'message_body': default_agreement_email_body(),
    }
    form = AgreementShareEmailForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        try:
            log_entry = send_agreement_email(
                agreement=agr,
                recipient_email=cd['recipient_email'],
                cc_list=cd['cc_emails'],
                subject=cd['subject'],
                message_body=cd['message_body'],
                user=request.user,
                request=request,
            )
            if log_entry.status == ModelAgreementEmailLog.STATUS_SENT:
                messages.success(request, f'Model Agreement {agr.agreement_id} emailed successfully to {cd["recipient_email"]}.')
            elif log_entry.status == ModelAgreementEmailLog.STATUS_PENDING:
                messages.info(request, f'Large Model Agreement {agr.agreement_id} queued for background email delivery to {cd["recipient_email"]}.')
            else:
                messages.error(request, f'Email delivery failed: {log_entry.failure_reason}')
        except FileNotFoundError as exc:
            messages.error(request, str(exc))
        return redirect('agreements:detail', pk=agr.pk)

    return render(
        request,
        'agreements/agreement_share_email.html',
        {
            'agreement': agr,
            'form': form,
            'active_nav': 'agreements',
        },
    )


@permission_check(lambda u: u.can_view_agreements, 'You do not have permission to view email share history.')
def agreement_email_history_view(request):
    q = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    qs = ModelAgreementEmailLog.objects.select_related('agreement', 'payment_receipt', 'haji', 'sent_by')
    if q:
        qs = qs.filter(
            Q(agreement_code__icontains=q)
            | Q(haji_name__icontains=q)
            | Q(recipient_email__icontains=q)
            | Q(subject__icontains=q)
        )
    if status:
        qs = qs.filter(status=status)

    paginator = Paginator(qs.order_by('-sent_at', '-id'), 25)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(
        request,
        'agreements/email_history.html',
        {
            'page_obj': page_obj,
            'q': q,
            'status': status,
            'status_choices': ModelAgreementEmailLog.STATUS_CHOICES,
            'active_nav': 'agreement_emails',
        },
    )


@permission_check(lambda u: u.can_view_reports or u.can_view_agreements, 'You do not have permission to view Agreement Reports.')
def agreement_reports_view(request):
    qs, filters = _filtered_agreements_qs(request)
    counts = {
        'total': qs.count(),
        'uploaded': qs.filter(status=ModelAgreement.STATUS_UPLOADED).count(),
        'draft': qs.filter(status=ModelAgreement.STATUS_DRAFT).count(),
        'shared': qs.filter(status=ModelAgreement.STATUS_SHARED).count(),
        'revised': qs.filter(status=ModelAgreement.STATUS_REVISED).count(),
        'archived': qs.filter(status=ModelAgreement.STATUS_ARCHIVED).count(),
    }
    headers = ['Agreement ID', 'Haji Name', 'Reg No', 'Agreement No', 'Title', 'Agreement Date', 'Status', 'Uploaded By', 'Uploaded Date']
    rows = [
        [
            a.agreement_id,
            a.haji.display_name,
            a.haji_registration_number,
            a.agreement_number,
            a.title,
            a.agreement_date.strftime('%d-%m-%Y'),
            a.status,
            a.uploaded_by.display_name if a.uploaded_by_id else '—',
            timezone.localtime(a.created_at).strftime('%d-%m-%Y'),
        ]
        for a in qs
    ]

    export_fmt = request.GET.get('export', '').strip().lower()
    if export_fmt == 'excel':
        return build_excel_response(
            'almuqaddas_agreements_report',
            'Model Agreements Report',
            headers,
            rows,
            summary_row=['TOTAL', f'{len(rows)} Agreements', '', '', '', '', '', '', ''],
            request=request,
        )
    if export_fmt == 'pdf':
        from reportlab.lib.units import mm
        widths = [24*mm, 38*mm, 24*mm, 32*mm, 48*mm, 26*mm, 24*mm, 31*mm, 26*mm]
        return build_pdf_response(
            'almuqaddas_agreements_report',
            'Model Agreements Report',
            headers,
            rows,
            summary_row=['TOTAL', f'{len(rows)} Agreements', '', '', '', '', '', '', ''],
            col_widths=widths,
            request=request,
        )

    return render(
        request,
        'agreements/agreement_reports.html',
        {
            'agreements': qs[:100],
            'counts': counts,
            'filters': filters,
            'status_choices': ModelAgreement.STATUS_CHOICES,
            'active_nav': 'agreement_reports',
        },
    )


@permission_check(lambda u: u.can_manage_agreements, 'You do not have permission to extract Model Agreement data.')
def agreement_extract_ocr_view(request, pk: int):
    """Run OCR/PDF extraction on an existing ModelAgreement and open the Review Screen (without auto-modifying finances)."""
    import hashlib
    from django.core.files.base import File
    from documents.models import HajiDocument
    from documents.tasks import dispatch_document_ocr

    agr = get_object_or_404(ModelAgreement.objects.select_related('haji'), pk=pk, haji__is_deleted=False)
    if not agr.pdf_file or not os.path.exists(agr.pdf_file.path):
        messages.error(request, 'Agreement PDF file is missing on disk.')
        return redirect('agreements:detail', pk=agr.pk)

    with open(agr.pdf_file.path, 'rb') as fh:
        raw_bytes = fh.read()
    fhash = hashlib.sha256(raw_bytes).hexdigest()

    existing_doc = HajiDocument.objects.filter(
        haji=agr.haji,
        document_type=HajiDocument.TYPE_AGREEMENT,
        file_sha256=fhash,
    ).order_by('-id').first()

    if existing_doc:
        doc = existing_doc
        if doc.ocr_status not in (HajiDocument.OCR_COMPLETED, HajiDocument.OCR_NEEDS_REVIEW):
            dispatch_document_ocr(doc.pk, sync=True)
    else:
        with open(agr.pdf_file.path, 'rb') as fh:
            doc = HajiDocument.objects.create(
                haji=agr.haji,
                document_type=HajiDocument.TYPE_AGREEMENT,
                title=agr.title,
                file=File(fh, name=os.path.basename(agr.original_filename or f'{agr.agreement_id}.pdf')),
                original_filename=os.path.basename(agr.original_filename or f'{agr.agreement_id}.pdf'),
                mime_type='application/pdf',
                file_size=len(raw_bytes),
                file_sha256=fhash,
                processing_status=HajiDocument.PROC_UPLOADED,
                ocr_status=HajiDocument.OCR_PENDING,
                uploaded_by=request.user,
            )
        dispatch_document_ocr(doc.pk, sync=True)

    return redirect('documents:ocr_review', doc_id=doc.pk)
