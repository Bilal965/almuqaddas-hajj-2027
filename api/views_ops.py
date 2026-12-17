"""Welcome Kit OTP, Bulk Import, Reports, Push Notifications, and Company Settings REST APIs."""
from decimal import Decimal
import csv
import io
from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.models import CompanySettings
from agreements.models import ModelAgreement
from agents.models import Agent
from bookings.models import Booking
from bulk_imports.importer import execute_bulk_import_batch
from bulk_imports.models import BulkImportBatch, BulkImportRow
from bulk_imports.parser import ImportParseError, parse_uploaded_import_file
from bulk_imports.schema import auto_map_headers, get_field_choices_grouped
from bulk_imports.validator import revalidate_batch
from hajis.models import Haji, WelcomeKitAuditLog, WelcomeKitHandover
from hajis.welcome_kit_otp import (
    authorize_offline_kit_exception,
    get_or_init_handover,
    request_welcome_kit_otp,
    verify_welcome_kit_otp,
)
from packages.models import Package
from reports.exports import build_excel_response, build_pdf_response
from reports.views import _compute_report_data
from .authentication import _client_ip
from .models import DevicePushToken, MobileNotification, NotificationPreference
from .notifications_service import dispatch_role_notification
from .permissions import (
    CanBulkImport,
    CanManageSettings,
    CanVerifyWelcomeKit,
    CanViewReports,
)
from .serializers import serialize_tenant_branding, serialize_welcome_kit


# ----------------------------------------------------------------------
# Welcome Kit Real-Time OTP APIs
# ----------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def welcome_kit_list_api(request):
    if not (request.user.can_verify_welcome_kit or request.user.can_view_welcome_kit_reports):
        return Response({'detail': 'Not authorized to view Welcome Kit records.'}, status=status.HTTP_403_FORBIDDEN)
    qs = Haji.objects.order_by('-serial_number')
    q = (request.GET.get('q') or '').strip()
    status_filter = (request.GET.get('status') or '').strip()
    if q:
        qs = qs.filter(Q(full_name__icontains=q) | Q(surname__icontains=q) | Q(contact_number__icontains=q))
    items = []
    for h in qs[:150]:
        ho = get_or_init_handover(h)
        if status_filter and ho.handover_status != status_filter:
            continue
        items.append(serialize_welcome_kit(ho))
    return Response({'results': items})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def haji_welcome_kit_status_api(request, haji_id: int):
    if not (request.user.can_verify_welcome_kit or request.user.can_view_welcome_kit_reports):
        return Response({'detail': 'Not authorized to view Welcome Kit status.'}, status=status.HTTP_403_FORBIDDEN)
    haji = get_object_or_404(Haji, pk=haji_id)
    handover = get_or_init_handover(haji)
    history = WelcomeKitAuditLog.objects.filter(haji=haji).select_related('actor').order_by('-created_at')[:20]
    return Response(
        {
            'handover': serialize_welcome_kit(handover),
            'history': [
                {
                    'id': log.pk,
                    'event_type': log.event_type,
                    'actor': log.actor.display_name if log.actor_id else 'System',
                    'sms_provider': log.sms_provider,
                    'sms_reference_id': log.sms_reference_id,
                    'details': log.details,
                    'created_at': log.created_at.isoformat(),
                }
                for log in history
            ],
        }
    )


@api_view(['POST'])
@permission_classes([CanVerifyWelcomeKit])
def welcome_kit_send_otp_api(request, haji_id: int):
    haji = get_object_or_404(Haji, pk=haji_id)
    is_resend = bool(request.data.get('resend'))
    try:
        res = request_welcome_kit_otp(
            haji,
            request.user,
            ip_address=_client_ip(request),
            is_resend=is_resend,
            request=request,
        )
        return Response({'detail': 'OTP sent successfully.', **res})
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@permission_classes([CanVerifyWelcomeKit])
def welcome_kit_verify_otp_api(request, haji_id: int):
    haji = get_object_or_404(Haji, pk=haji_id)
    otp_code = str(request.data.get('otp') or request.data.get('otp_code') or '').strip()
    remarks = str(request.data.get('remarks') or '').strip()
    try:
        res = verify_welcome_kit_otp(
            haji,
            otp_code,
            request.user,
            remarks=remarks,
            ip_address=_client_ip(request),
            request=request,
        )
        dispatch_role_notification(
            event_type=MobileNotification.EVENT_WELCOME_KIT_DELIVERED,
            title='Welcome Kit Delivered',
            body=f'Welcome Kit handover verified via OTP for {haji.display_name}.',
            deep_link=f'/hajis/{haji.pk}',
            haji_id=haji.pk,
            resource_type='welcome_kit',
            resource_id=haji.pk,
            exclude_user_id=request.user.pk,
        )
        return Response({'detail': 'Welcome Kit Successfully Delivered!', **res})
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@permission_classes([CanVerifyWelcomeKit])
def welcome_kit_exception_api(request, haji_id: int):
    if not request.user.can_authorize_welcome_kit_exception:
        return Response({'detail': 'Only Company Admin can authorize offline exceptions.'}, status=status.HTTP_403_FORBIDDEN)
    haji = get_object_or_404(Haji, pk=haji_id)
    reason = str(request.data.get('reason') or '').strip()
    remarks = str(request.data.get('remarks') or '').strip()
    try:
        handover = authorize_offline_kit_exception(
            haji,
            request.user,
            reason=reason,
            remarks=remarks,
            ip_address=_client_ip(request),
            request=request,
        )
        return Response({'detail': 'Offline exception recorded.', 'handover': serialize_welcome_kit(handover)})
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


# ----------------------------------------------------------------------
# Bulk Excel / CSV Import APIs
# ----------------------------------------------------------------------

def _serialize_batch(batch: BulkImportBatch) -> dict:
    return {
        'id': batch.pk,
        'batch_code': batch.batch_code,
        'original_filename': batch.original_filename,
        'file_format': batch.file_format,
        'file_size': batch.file_size,
        'status': batch.status,
        'detected_headers': batch.detected_headers_json,
        'column_mapping': batch.column_mapping_json,
        'total_columns': batch.total_columns,
        'total_rows': batch.total_rows,
        'ready_count': batch.ready_count,
        'duplicate_count': batch.duplicate_count,
        'error_count': batch.error_count,
        'needs_review_count': batch.needs_review_count,
        'processed_count': batch.processed_count,
        'imported_count': batch.imported_count,
        'skipped_count': batch.skipped_count,
        'failed_count': batch.failed_count,
        'summary_message': batch.summary_message,
        'last_error': batch.last_error,
        'uploaded_by': batch.uploaded_by.display_name if batch.uploaded_by_id else '',
        'created_at': batch.created_at.isoformat() if batch.created_at else None,
        'completed_at': batch.completed_at.isoformat() if batch.completed_at else None,
    }


@api_view(['GET'])
@permission_classes([CanBulkImport])
def bulk_import_list_api(request):
    batches = BulkImportBatch.objects.select_related('uploaded_by').order_by('-created_at')[:50]
    return Response(
        {
            'results': [_serialize_batch(b) for b in batches],
            'field_choices': get_field_choices_grouped(),
        }
    )


@api_view(['POST'])
@permission_classes([CanBulkImport])
@parser_classes([MultiPartParser, FormParser])
def bulk_import_upload_api(request):
    uploaded = request.FILES.get('file')
    if not uploaded:
        return Response({'detail': 'Excel or CSV file is required.'}, status=status.HTTP_400_BAD_REQUEST)
    settings_obj = CompanySettings.get_solo()
    try:
        parsed = parse_uploaded_import_file(uploaded, max_rows=settings_obj.max_bulk_import_rows)
    except ImportParseError as exc:
        return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    default_agent_id = request.data.get('default_agent_id')
    default_package_id = request.data.get('default_package_id')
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
    BulkImportRow.objects.bulk_create(
        [
            BulkImportRow(
                batch=batch,
                row_number=r['row_number'],
                sheet_name=r.get('sheet_name', '')[:100],
                raw_json=r['data'],
            )
            for r in parsed.rows
        ],
        batch_size=250,
    )
    revalidate_batch(batch)
    batch.refresh_from_db()
    return Response(_serialize_batch(batch), status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([CanBulkImport])
def bulk_import_detail_api(request, pk: int):
    batch = get_object_or_404(BulkImportBatch, pk=pk)
    status_filter = (request.GET.get('status') or '').strip()
    rows_qs = batch.rows.order_by('row_number')
    if status_filter:
        rows_qs = rows_qs.filter(validation_status=status_filter)
    return Response(
        {
            'batch': _serialize_batch(batch),
            'rows': [
                {
                    'id': r.pk,
                    'row_number': r.row_number,
                    'display_name': r.display_name,
                    'display_contact': r.display_contact,
                    'display_passport': r.display_passport,
                    'display_pan': r.display_pan,
                    'display_aadhaar_masked': r.display_aadhaar_masked,
                    'display_agent': r.display_agent,
                    'display_package': r.display_package,
                    'validation_status': r.validation_status,
                    'import_status': r.import_status,
                    'errors': r.errors_json,
                    'warnings': r.warnings_json,
                }
                for r in rows_qs[:250]
            ],
        }
    )


@api_view(['POST'])
@permission_classes([CanBulkImport])
def bulk_import_remap_api(request, pk: int):
    batch = get_object_or_404(BulkImportBatch, pk=pk)
    if 'column_mapping' in request.data and isinstance(request.data['column_mapping'], dict):
        batch.column_mapping_json = request.data['column_mapping']
    if 'default_agent_id' in request.data:
        aid = request.data.get('default_agent_id')
        batch.default_agent = Agent.objects.filter(pk=aid, is_active=True).first() if aid else None
    if 'default_package_id' in request.data:
        pid = request.data.get('default_package_id')
        batch.default_package = Package.objects.filter(pk=pid, is_active=True).first() if pid else None
    batch.save()
    revalidate_batch(batch)
    batch.refresh_from_db()
    return Response(_serialize_batch(batch))


@api_view(['POST'])
@permission_classes([CanBulkImport])
def bulk_import_confirm_api(request, pk: int):
    batch = get_object_or_404(BulkImportBatch, pk=pk)
    if batch.status == BulkImportBatch.STATUS_COMPLETED:
        return Response(_serialize_batch(batch))
    execute_bulk_import_batch(batch.pk, actor_user_id=request.user.pk)
    batch.refresh_from_db()
    return Response(_serialize_batch(batch))


@api_view(['GET'])
@permission_classes([CanBulkImport])
def bulk_import_errors_csv_api(request, pk: int):
    batch = get_object_or_404(BulkImportBatch, pk=pk)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['Row', 'Name', 'Contact', 'Status', 'Errors'])
    for r in batch.rows.exclude(validation_status=BulkImportRow.VAL_READY).order_by('row_number'):
        writer.writerow([r.row_number, r.display_name, r.display_contact, r.validation_status, '; '.join(r.errors_json or [])])
    resp = HttpResponse(buf.getvalue(), content_type='text/csv')
    resp['Content-Disposition'] = f'attachment; filename="{batch.batch_code}_errors.csv"'
    return resp


# ----------------------------------------------------------------------
# Reports & Exports APIs
# ----------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([CanViewReports])
def reports_api(request):
    report_type = (request.GET.get('type') or 'daily').strip()
    export_fmt = (request.GET.get('export') or '').strip().lower()

    if report_type == 'agents':
        agents = Agent.objects.annotate(
            total_bookings=Count('bookings', filter=Q(bookings__is_active=True, bookings__haji__is_deleted=False)),
            total_business=Sum('bookings__agreement_amount', filter=Q(bookings__is_active=True, bookings__haji__is_deleted=False)),
            total_received=Sum('bookings__total_paid', filter=Q(bookings__is_active=True, bookings__haji__is_deleted=False)),
        )
        title = 'Agent Performance Report'
        headers = ['Agent ID', 'Agent Name', 'Mobile', 'Bookings', 'Agreement Amount (₹)', 'Received (₹)']
        rows = [
            [a.agent_id, a.name, a.contact_number, a.total_bookings or 0, a.total_business or Decimal('0.00'), a.total_received or Decimal('0.00')]
            for a in agents
        ]
        summary = [
            'TOTAL',
            '',
            '',
            sum(r[3] for r in rows),
            sum((r[4] for r in rows), Decimal('0.00')),
            sum((r[5] for r in rows), Decimal('0.00')),
        ]
    elif report_type == 'welcome_kit':
        qs = WelcomeKitHandover.objects.select_related('haji', 'handed_over_by').filter(haji__is_deleted=False).order_by('-updated_at')[:200]
        title = 'Welcome Kit Handover Report'
        headers = ['Reg No', 'Haji Name', 'Status', 'OTP Status', 'Handed By', 'Date']
        rows = [
            [
                f'HAJ-{w.haji.serial_number:04d}',
                w.haji.display_name,
                w.get_handover_status_display(),
                w.otp_status,
                w.handed_over_by.display_name if w.handed_over_by_id else '-',
                w.delivered_at.strftime('%d-%b-%Y %H:%M') if w.delivered_at else '-',
            ]
            for w in qs
        ]
        summary = ['TOTAL', f'{len(rows)} records', '', '', '', '']
    elif report_type == 'agreements':
        qs = ModelAgreement.objects.select_related('haji', 'uploaded_by').order_by('-created_at')[:200]
        title = 'Model Agreements Report'
        headers = ['Agreement ID', 'Reg No', 'Haji Name', 'Agreement No', 'Status', 'Date']
        rows = [
            [a.agreement_id, a.haji_registration_number, a.haji.display_name, a.agreement_number, a.status, a.agreement_date.strftime('%d-%b-%Y')]
            for a in qs
        ]
        summary = ['TOTAL', f'{len(rows)} agreements', '', '', '', '']
    else:
        valid = {'daily', 'monthly', 'package', 'haji', 'pending', 'fully_paid', 'partially_paid', 'unpaid', 'reference'}
        if report_type not in valid:
            report_type = 'daily'
        title, headers, rows, summary = _compute_report_data(report_type, request)

    if export_fmt == 'excel':
        return build_excel_response(f'crm_{report_type}_report', title, headers, rows, summary_row=summary, request=request)
    if export_fmt == 'pdf':
        pdf_headers = [h.replace('₹', 'Rs.') for h in headers]
        return build_pdf_response(f'crm_{report_type}_report', title, pdf_headers, rows, summary_row=summary, request=request)

    str_rows = [[str(cell) if isinstance(cell, Decimal) else cell for cell in row] for row in rows[:200]]
    str_summary = [str(cell) if isinstance(cell, Decimal) else cell for cell in summary]
    return Response(
        {
            'type': report_type,
            'title': title,
            'headers': headers,
            'rows': str_rows,
            'summary': str_summary,
            'available_types': [
                {'key': 'daily', 'label': 'Daily Collection'},
                {'key': 'monthly', 'label': 'Monthly Collection'},
                {'key': 'package', 'label': 'Package-wise'},
                {'key': 'haji', 'label': 'Haji-wise'},
                {'key': 'pending', 'label': 'Pending Payments'},
                {'key': 'fully_paid', 'label': 'Fully Paid'},
                {'key': 'partially_paid', 'label': 'Partially Paid'},
                {'key': 'unpaid', 'label': 'Unpaid'},
                {'key': 'reference', 'label': 'Reference Register'},
                {'key': 'agents', 'label': 'Agent Performance'},
                {'key': 'welcome_kit', 'label': 'Welcome Kit Handovers'},
                {'key': 'agreements', 'label': 'Model Agreements'},
            ],
        }
    )


# ----------------------------------------------------------------------
# Push Notifications & Tenant Settings APIs
# ----------------------------------------------------------------------

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def register_push_token_api(request):
    token = str(request.data.get('expo_push_token') or '').strip()
    if not token:
        return Response({'detail': 'expo_push_token is required.'}, status=status.HTTP_400_BAD_REQUEST)
    platform = str(request.data.get('platform') or DevicePushToken.PLATFORM_ANDROID).strip().lower()
    if platform not in ('ios', 'android', 'web'):
        platform = DevicePushToken.PLATFORM_ANDROID
    obj, _ = DevicePushToken.objects.update_or_create(
        expo_push_token=token[:255],
        defaults={
            'user': request.user,
            'platform': platform,
            'device_name': str(request.data.get('device_name') or '').strip()[:120],
            'app_version': str(request.data.get('app_version') or '').strip()[:32],
            'is_active': True,
        },
    )
    return Response({'id': obj.pk, 'is_active': obj.is_active})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def notification_list_api(request):
    qs = MobileNotification.objects.filter(recipient=request.user).order_by('-created_at')
    if request.GET.get('unread') == '1':
        qs = qs.filter(is_read=False)
    items = [
        {
            'id': n.pk,
            'event_type': n.event_type,
            'title': n.title,
            'body': n.body,
            'deep_link': n.deep_link,
            'haji_id': n.haji_id,
            'resource_type': n.resource_type,
            'resource_id': n.resource_id,
            'is_read': n.is_read,
            'created_at': n.created_at.isoformat(),
        }
        for n in qs[:100]
    ]
    unread_count = MobileNotification.objects.filter(recipient=request.user, is_read=False).count()
    return Response({'unread_count': unread_count, 'results': items})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def notification_mark_read_api(request, pk: int | None = None):
    now = timezone.now()
    if pk is not None:
        n = get_object_or_404(MobileNotification, pk=pk, recipient=request.user)
        if not n.is_read:
            n.is_read = True
            n.read_at = now
            n.save(update_fields=['is_read', 'read_at'])
        return Response({'id': n.pk, 'is_read': True})
    MobileNotification.objects.filter(recipient=request.user, is_read=False).update(is_read=True, read_at=now)
    return Response({'detail': 'All notifications marked as read.'})


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def notification_preferences_api(request):
    pref = NotificationPreference.get_for_user(request.user)
    fields = (
        'push_enabled',
        'haji_updates',
        'payment_alerts',
        'document_expiry_alerts',
        'welcome_kit_alerts',
        'agreement_alerts',
        'departure_alerts',
    )
    if request.method == 'PATCH':
        for f in fields:
            if f in request.data:
                setattr(pref, f, bool(request.data.get(f)))
        pref.save()
    return Response({f: getattr(pref, f) for f in fields})


@api_view(['GET', 'PATCH'])
@permission_classes([CanManageSettings])
def company_settings_api(request):
    cs = CompanySettings.get_solo()
    if request.method == 'PATCH':
        for f in (
            'company_name',
            'short_name',
            'tagline',
            'primary_color',
            'secondary_color',
            'office_address',
            'city',
            'state',
            'country',
            'contact_phone',
            'contact_email',
            'support_email',
            'website',
            'default_currency',
            'default_country',
        ):
            if f in request.data:
                setattr(cs, f, str(request.data.get(f) or '').strip())
        for bf in ('passport_strict_validation', 'passport_allow_old_format', 'passport_allow_new_format'):
            if bf in request.data:
                setattr(cs, bf, bool(request.data.get(bf)))
        cs.save()
    return Response(
        {
            'branding': serialize_tenant_branding(getattr(request, 'tenant', None), request=request),
            'passport_settings': {
                'passport_strict_validation': cs.passport_strict_validation,
                'passport_allow_old_format': cs.passport_allow_old_format,
                'passport_allow_new_format': cs.passport_allow_new_format,
                'passport_custom_patterns': cs.passport_custom_patterns,
            },
            'welcome_kit_otp': {
                'expiry_minutes': cs.welcome_kit_otp_expiry_minutes,
                'max_attempts': cs.welcome_kit_otp_max_attempts,
                'resend_cooldown_seconds': cs.welcome_kit_otp_resend_cooldown_seconds,
            },
        }
    )
