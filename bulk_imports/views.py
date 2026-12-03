import csv
import io
import json
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import CompanySettings
from agents.models import Agent
from audit.utils import log_audit_event
from packages.models import Package
from tenant_core.permissions import enforce_storage_quota, enforce_subscription_writable
from tenant_core.state import get_current_tenant

from .models import BulkImportBatch, BulkImportRow
from .parser import ImportParseError, parse_uploaded_import_file
from .schema import auto_map_headers, get_field_choices_grouped
from .tasks import dispatch_bulk_import
from .templates_builder import build_sample_csv_response, build_sample_xlsx_response
from .validator import revalidate_batch


def _require_bulk_import_perm(request):
    if not getattr(request.user, 'can_bulk_import', False):
        raise PermissionDenied('You do not have permission to access Bulk Haji Imports.')


@login_required
def import_upload_view(request):
    _require_bulk_import_perm(request)
    settings_obj = CompanySettings.get_solo()
    active_agents = Agent.objects.filter(is_active=True).order_by('agent_id', 'name')
    active_packages = Package.objects.filter(is_active=True).order_by('name')
    recent_batches = BulkImportBatch.objects.select_related('uploaded_by')[:5]

    if request.method == 'POST':
        company = get_current_tenant()
        if company is not None:
            enforce_subscription_writable(company)

        uploaded = request.FILES.get('import_file')
        if not uploaded:
            messages.error(request, 'Please select an Excel (.xlsx, .xls) or CSV (.csv) file to upload.')
            return render(request, 'bulk_imports/upload.html', {
                'settings_obj': settings_obj,
                'active_agents': active_agents,
                'active_packages': active_packages,
                'recent_batches': recent_batches,
            })

        if company is not None:
            enforce_storage_quota(company, incoming_bytes=getattr(uploaded, 'size', 0))

        try:
            parsed = parse_uploaded_import_file(uploaded, max_rows=settings_obj.max_bulk_import_rows)
        except ImportParseError as exc:
            messages.error(request, str(exc))
            return render(request, 'bulk_imports/upload.html', {
                'settings_obj': settings_obj,
                'active_agents': active_agents,
                'active_packages': active_packages,
                'recent_batches': recent_batches,
            })

        default_agent_id = request.POST.get('default_agent') or None
        default_package_id = request.POST.get('default_package') or None
        default_agent = Agent.objects.filter(pk=default_agent_id, is_active=True).first() if default_agent_id else None
        default_package = Package.objects.filter(pk=default_package_id, is_active=True).first() if default_package_id else None

        auto_mapping = auto_map_headers(parsed.headers)

        batch = BulkImportBatch.objects.create(
            uploaded_file=uploaded,
            original_filename=(uploaded.name or 'import_file')[:255],
            file_format=parsed.file_format,
            file_size=getattr(uploaded, 'size', 0) or 0,
            detected_headers_json=parsed.headers,
            column_mapping_json=auto_mapping,
            default_agent=default_agent,
            default_package=default_package,
            total_columns=parsed.total_columns,
            total_rows=len(parsed.rows),
            uploaded_by=request.user,
        )

        row_objs = [
            BulkImportRow(
                batch=batch,
                row_number=r['row_number'],
                sheet_name=r.get('sheet_name', '')[:100],
                raw_json=r['data'],
            )
            for r in parsed.rows
        ]
        BulkImportRow.objects.bulk_create(row_objs, batch_size=250)
        revalidate_batch(batch)

        try:
            log_audit_event(
                action='BULK_IMPORT_UPLOAD',
                model_name='BulkImportBatch',
                object_id=batch.pk,
                object_repr=batch.batch_code,
                changes={'filename': batch.original_filename, 'total_rows': batch.total_rows, 'total_columns': batch.total_columns},
                notes=f'Uploaded {batch.original_filename} ({batch.total_rows} rows detected).',
                request=request,
            )
        except Exception:
            pass

        msg = f'Detected {batch.total_rows} data rows and {batch.total_columns} columns in {batch.original_filename}.'
        if parsed.skipped_sample_rows:
            msg += f' Skipped {parsed.skipped_sample_rows} sample [EXAMPLE] row(s).'
        messages.success(request, msg)
        return redirect('bulk_imports:preview', batch_id=batch.pk)

    return render(request, 'bulk_imports/upload.html', {
        'settings_obj': settings_obj,
        'active_agents': active_agents,
        'active_packages': active_packages,
        'recent_batches': recent_batches,
    })


@login_required
def download_sample_xlsx_view(request):
    _require_bulk_import_perm(request)
    return build_sample_xlsx_response()


@login_required
def download_sample_csv_view(request):
    _require_bulk_import_perm(request)
    return build_sample_csv_response()


def _collect_unresolved_labels(batch: BulkImportBatch):
    """Identify unmatched Agent and Package values in review/error rows for manual mapping overrides."""
    mapping = batch.column_mapping_json or {}
    reverse = {v: k for k, v in mapping.items() if v}
    agent_col = reverse.get('agent')
    pkg_col = reverse.get('package_name')

    unresolved_agents = []
    unresolved_packages = []
    seen_ag = set()
    seen_pkg = set()

    for row_obj in batch.rows.only('raw_json', 'resolved_agent', 'resolved_package'):
        raw = row_obj.raw_json or {}
        if agent_col and not row_obj.resolved_agent_id:
            val = str(raw.get(agent_col, '') or '').strip()
            if val and val not in seen_ag:
                seen_ag.add(val)
                unresolved_agents.append(val)
        if pkg_col and not row_obj.resolved_package_id:
            val = str(raw.get(pkg_col, '') or '').strip()
            if val and val not in seen_pkg:
                seen_pkg.add(val)
                unresolved_packages.append(val)
    return unresolved_agents, unresolved_packages


@login_required
def import_preview_view(request, batch_id: int):
    _require_bulk_import_perm(request)
    batch = get_object_or_404(BulkImportBatch, pk=batch_id)

    if batch.status in {
        BulkImportBatch.STATUS_PROCESSING,
        BulkImportBatch.STATUS_COMPLETED,
        BulkImportBatch.STATUS_PARTIAL,
    } and request.method == 'GET':
        return redirect('bulk_imports:detail', batch_id=batch.pk)

    active_agents = Agent.objects.filter(is_active=True).order_by('agent_id', 'name')
    active_packages = Package.objects.filter(is_active=True).order_by('name')

    if request.method == 'POST':
        action = request.POST.get('action', '')
        company = get_current_tenant()
        if company is not None and action in {'update_mapping', 'confirm_import'}:
            enforce_subscription_writable(company)

        if action == 'update_mapping':
            new_mapping = {}
            used_targets = set()
            for idx, hdr in enumerate(batch.detected_headers_json or []):
                selected = (request.POST.get(f'map_col_{idx}') or '').strip()
                if selected and selected in used_targets:
                    messages.warning(request, f'CRM field "{selected}" was selected twice; duplicate mapping ignored.')
                    selected = ''
                if selected:
                    used_targets.add(selected)
                new_mapping[hdr] = selected

            default_agent_id = request.POST.get('default_agent') or None
            default_package_id = request.POST.get('default_package') or None
            batch.default_agent = Agent.objects.filter(pk=default_agent_id, is_active=True).first() if default_agent_id else None
            batch.default_package = Package.objects.filter(pk=default_package_id, is_active=True).first() if default_package_id else None

            ag_overrides = {}
            for key, val in request.POST.items():
                if key.startswith('agent_override_label_') and val:
                    idx_suffix = key[len('agent_override_label_'):]
                    target_id = request.POST.get(f'agent_override_target_{idx_suffix}')
                    if target_id:
                        ag_overrides[val] = int(target_id)

            pkg_overrides = {}
            for key, val in request.POST.items():
                if key.startswith('pkg_override_label_') and val:
                    idx_suffix = key[len('pkg_override_label_'):]
                    target_id = request.POST.get(f'pkg_override_target_{idx_suffix}')
                    if target_id:
                        pkg_overrides[val] = int(target_id)

            batch.column_mapping_json = new_mapping
            batch.agent_overrides_json = ag_overrides
            batch.package_overrides_json = pkg_overrides
            batch.save(update_fields=[
                'column_mapping_json', 'default_agent', 'default_package',
                'agent_overrides_json', 'package_overrides_json', 'updated_at',
            ])
            revalidate_batch(batch)
            messages.success(request, f'Mapping updated and all {batch.total_rows} rows re-validated.')
            return redirect('bulk_imports:preview', batch_id=batch.pk)

        if action == 'cancel':
            batch.status = BulkImportBatch.STATUS_CANCELLED
            batch.summary_message = 'Import cancelled before execution by staff.'
            batch.save(update_fields=['status', 'summary_message', 'updated_at'])
            messages.info(request, f'Bulk import {batch.batch_code} was cancelled.')
            return redirect('bulk_imports:history')

        if action == 'confirm_import':
            if batch.ready_count <= 0:
                messages.error(request, 'There are no valid ("Ready to Import") rows in this batch to import.')
                return redirect('bulk_imports:preview', batch_id=batch.pk)
            if request.POST.get('confirm_checkbox') != '1':
                messages.error(request, 'Please check the confirmation checkbox to start the bulk import.')
                return redirect('bulk_imports:preview', batch_id=batch.pk)

            batch.confirmed_by = request.user
            batch.confirmed_at = timezone.now()
            batch.status = BulkImportBatch.STATUS_PROCESSING
            batch.started_at = timezone.now()
            batch.save(update_fields=['confirmed_by', 'confirmed_at', 'status', 'started_at', 'updated_at'])

            dispatch_bulk_import(batch, actor_user_id=request.user.pk)
            messages.success(request, f'Bulk import {batch.batch_code} execution started for {batch.ready_count} Haji records.')
            return redirect('bulk_imports:detail', batch_id=batch.pk)

    category_filter = (request.GET.get('category') or 'ALL').upper()
    rows_qs = batch.rows.select_related('resolved_agent', 'resolved_package').order_by('row_number', 'id')
    if category_filter in {
        BulkImportRow.CAT_READY,
        BulkImportRow.CAT_DUPLICATE,
        BulkImportRow.CAT_ERROR,
        BulkImportRow.CAT_NEEDS_REVIEW,
    }:
        rows_qs = rows_qs.filter(category=category_filter)

    paginator = Paginator(rows_qs, 50)
    page_obj = paginator.get_page(request.GET.get('page'))

    mapping_rows = [
        {
            'index': idx,
            'header': hdr,
            'selected': (batch.column_mapping_json or {}).get(hdr, ''),
        }
        for idx, hdr in enumerate(batch.detected_headers_json or [])
    ]
    unresolved_agents, unresolved_packages = _collect_unresolved_labels(batch)

    return render(request, 'bulk_imports/preview_confirm.html', {
        'batch': batch,
        'page_obj': page_obj,
        'category_filter': category_filter,
        'mapping_rows': mapping_rows,
        'field_groups': get_field_choices_grouped(),
        'active_agents': active_agents,
        'active_packages': active_packages,
        'unresolved_agents': unresolved_agents,
        'unresolved_packages': unresolved_packages,
        'can_view_sensitive': getattr(request.user, 'can_view_sensitive_identity', False),
    })


@login_required
def import_status_api_view(request, batch_id: int):
    _require_bulk_import_perm(request)
    batch = get_object_or_404(BulkImportBatch, pk=batch_id)
    return JsonResponse({
        'batch_code': batch.batch_code,
        'status': batch.status,
        'total_rows': batch.total_rows,
        'ready_count': batch.ready_count,
        'processed_count': batch.processed_count,
        'imported_count': batch.imported_count,
        'skipped_count': batch.skipped_count,
        'failed_count': batch.failed_count,
        'progress_percent': batch.progress_percent,
        'summary_message': batch.summary_message,
        'last_error': batch.last_error,
        'is_finished': batch.status in {
            BulkImportBatch.STATUS_COMPLETED,
            BulkImportBatch.STATUS_PARTIAL,
            BulkImportBatch.STATUS_FAILED,
            BulkImportBatch.STATUS_CANCELLED,
        },
    })


@login_required
def import_history_view(request):
    _require_bulk_import_perm(request)
    qs = BulkImportBatch.objects.select_related('uploaded_by', 'confirmed_by').order_by('-created_at', '-id')
    status_filter = (request.GET.get('status') or '').strip()
    if status_filter:
        qs = qs.filter(status=status_filter)

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'bulk_imports/history.html', {
        'page_obj': page_obj,
        'status_filter': status_filter,
        'status_choices': BulkImportBatch.STATUS_CHOICES,
    })


@login_required
def import_batch_detail_view(request, batch_id: int):
    _require_bulk_import_perm(request)
    batch = get_object_or_404(BulkImportBatch.objects.select_related('uploaded_by', 'confirmed_by', 'default_agent', 'default_package'), pk=batch_id)

    if request.method == 'POST' and request.POST.get('action') == 'retry_failed':
        company = get_current_tenant()
        if company is not None:
            enforce_subscription_writable(company)
        batch.status = BulkImportBatch.STATUS_PROCESSING
        batch.last_error = ''
        batch.save(update_fields=['status', 'last_error', 'updated_at'])
        dispatch_bulk_import(batch, actor_user_id=request.user.pk)
        messages.info(request, f'Retrying remaining non-imported READY rows for {batch.batch_code}.')
        return redirect('bulk_imports:detail', batch_id=batch.pk)

    status_filter = (request.GET.get('exec') or 'ALL').upper()
    rows_qs = batch.rows.select_related('created_haji', 'created_booking', 'resolved_agent', 'resolved_package').order_by('row_number', 'id')
    if status_filter in {
        BulkImportRow.EXEC_IMPORTED,
        BulkImportRow.EXEC_SKIPPED,
        BulkImportRow.EXEC_FAILED,
        BulkImportRow.EXEC_PENDING,
    }:
        rows_qs = rows_qs.filter(execution_status=status_filter)

    paginator = Paginator(rows_qs, 50)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'bulk_imports/batch_detail.html', {
        'batch': batch,
        'page_obj': page_obj,
        'exec_filter': status_filter,
    })


@login_required
def download_error_report_view(request, batch_id: int):
    _require_bulk_import_perm(request)
    batch = get_object_or_404(BulkImportBatch, pk=batch_id)
    fmt = (request.GET.get('format') or 'xlsx').lower()

    rows = list(
        batch.rows.exclude(category=BulkImportRow.CAT_READY, execution_status=BulkImportRow.EXEC_IMPORTED)
        .filter(
            category__in=[BulkImportRow.CAT_DUPLICATE, BulkImportRow.CAT_ERROR, BulkImportRow.CAT_NEEDS_REVIEW]
        )
        | batch.rows.filter(execution_status=BulkImportRow.EXEC_FAILED)
    )
    rows = sorted(set(rows), key=lambda r: (r.row_number, r.id))

    headers = [
        'Excel Row #', 'Full Name', 'Contact Number', 'Passport (Masked)', 'PAN (Masked)',
        'Aadhaar (Masked)', 'Agent', 'Package', 'Category', 'Execution Status', 'Error / Review Details',
    ]

    from .parser import sanitize_excel_export_cell

    table_rows = []
    for r in rows:
        details = '; '.join((r.errors_json or []) + (r.warnings_json or []))
        if r.execution_note and r.execution_status == BulkImportRow.EXEC_FAILED:
            details = f'{details}; {r.execution_note}' if details else r.execution_note
        table_rows.append([
            r.row_number,
            sanitize_excel_export_cell(r.full_name),
            sanitize_excel_export_cell(r.contact_number),
            sanitize_excel_export_cell(r.passport_masked),
            sanitize_excel_export_cell(r.pan_masked),
            sanitize_excel_export_cell(r.aadhaar_masked),
            sanitize_excel_export_cell(r.agent_label),
            sanitize_excel_export_cell(r.package_name),
            r.get_category_display(),
            r.get_execution_status_display(),
            sanitize_excel_export_cell(details or 'Skipped'),
        ])

    if fmt == 'csv':
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(headers)
        for tr in table_rows:
            writer.writerow(tr)
        resp = HttpResponse(buf.getvalue().encode('utf-8-sig'), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="{batch.batch_code}_Error_Report.csv"'
        return resp

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Import Error Report'
    for col_i, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_i, value=h)
        cell.fill = PatternFill('solid', fgColor='B91C1C')
        cell.font = Font(bold=True, color='FFFFFF', size=10)
        cell.alignment = Alignment(horizontal='center', vertical='center')
        ws.column_dimensions[get_column_letter(col_i)].width = 24 if col_i < len(headers) else 52
    for r_i, tr in enumerate(table_rows, start=2):
        for c_i, val in enumerate(tr, start=1):
            ws.cell(row=r_i, column=c_i, value=val)
    ws.freeze_panes = 'A2'

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="{batch.batch_code}_Error_Report.xlsx"'
    return resp
