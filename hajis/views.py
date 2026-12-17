"""Views for Dashboard, Haji list, registration, editing, OCR drafts, profile, printing, exports, and soft delete."""
import hashlib
import io
import json
import os
import uuid
from datetime import timedelta
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Case, DecimalField, F, Prefetch, Q, Sum, Value, When
from django.db.models.functions import Coalesce, TruncMonth
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from accounts.models import CompanySettings, CustomUser
from accounts.permissions import permission_check
from agents.models import Agent
from audit.utils import compute_model_diff, get_client_ip, log_audit_event
from bookings.models import Booking
from documents.forms import HajiDocumentUploadForm
from documents.models import DocumentExtraction, HajiDocument
from documents.views import _serialize_ocr_status
from hajis.forms import HajiChecklistUpdateForm, HajiRegistrationForm, HajiTravelUpdateForm
from hajis.models import (
    Haji,
    HajiRegistrationDraft,
    WelcomeKitAuditLog,
    WelcomeKitHandover,
    WelcomeKitOTPAttempt,
)
from hajis.welcome_kit_otp import (
    authorize_offline_kit_exception,
    get_or_init_handover,
    mask_mobile_number,
    request_welcome_kit_otp,
    verify_welcome_kit_otp,
)
from hajis.templatetags.crm_filters import format_indian_currency
from hajis.validators import (
    DUPLICATE_AADHAAR_MSG,
    DUPLICATE_CONTACT_MSG,
    DUPLICATE_PAN_MSG,
    DUPLICATE_PASSPORT_MSG,
    compute_sensitive_hash,
    normalize_aadhaar,
    normalize_pan,
    normalize_passport,
    normalize_phone_number,
)
from packages.models import Package
from payments.models import PaymentTransaction
from reports.exports import build_excel_response, build_pdf_response
from tenant_core.permissions import enforce_haji_quota, enforce_storage_quota
from tenant_core.state import get_current_tenant, get_current_tenant_slug


def _build_filtered_haji_queryset(request):
    """Apply search and filter parameters consistently across dashboard, lists, exports, and AJAX search."""
    q = request.GET.get('q', '').strip()
    package_id = request.GET.get('package', '').strip()
    agent_id = request.GET.get('agent', '').strip()
    room_sharing = request.GET.get('room_sharing', '').strip()
    booking_date = request.GET.get('booking_date', '').strip()
    payment_status = request.GET.get('payment_status', '').strip()
    passport_status = request.GET.get('passport_status', '').strip()
    departure_place = request.GET.get('departure_place', '').strip()
    arrival_place = request.GET.get('arrival_place', '').strip()
    tentative_departure_date = request.GET.get('tentative_departure_date', '').strip()
    tentative_arrival_date = request.GET.get('tentative_arrival_date', '').strip()
    travel_alert = request.GET.get('travel_alert', '').strip()

    today = timezone.localdate()

    qs = Haji.objects.prefetch_related(
        Prefetch(
            'bookings',
            queryset=Booking.objects.filter(is_active=True)
            .select_related('package', 'agent')
            .order_by('-booking_date', '-id'),
        )
    )

    if q:
        q_filter = (
            Q(full_name__icontains=q)
            | Q(surname__icontains=q)
            | Q(contact_number__icontains=q)
            | Q(normalized_contact__icontains=q)
            | Q(departure_place__icontains=q)
            | Q(arrival_place__icontains=q)
            | Q(city__icontains=q)
            | Q(state__icontains=q)
            | Q(pin_code__icontains=q)
            | Q(bookings__agent__name__icontains=q)
            | Q(bookings__agent__agent_id__icontains=q)
        )
        if request.user.can_view_sensitive_identity:
            q_filter |= Q(passport_number__icontains=q)
        if q.isdigit():
            q_filter |= Q(serial_number=int(q))
        qs = qs.filter(q_filter)

    if package_id:
        qs = qs.filter(bookings__is_active=True, bookings__package_id=package_id)
    if agent_id:
        qs = qs.filter(bookings__is_active=True, bookings__agent_id=agent_id)
    if room_sharing:
        qs = qs.filter(bookings__is_active=True, bookings__room_sharing=room_sharing)
    if booking_date:
        qs = qs.filter(bookings__is_active=True, bookings__booking_date=booking_date)
    if payment_status:
        if payment_status == 'PENDING_ALL':
            qs = qs.filter(
                bookings__is_active=True,
                bookings__payment_status__in=[Booking.STATUS_UNPAID, Booking.STATUS_PARTIALLY_PAID],
            )
        elif payment_status == 'FULLY_PAID':
            qs = qs.filter(
                bookings__is_active=True,
                bookings__payment_status__in=[Booking.STATUS_FULLY_PAID, Booking.STATUS_OVERPAID],
            )
        else:
            qs = qs.filter(bookings__is_active=True, bookings__payment_status=payment_status)

    # Passport expiry filtering (authorized roles only)
    if passport_status and request.user.can_view_sensitive_identity:
        if passport_status == 'EXPIRED':
            qs = qs.filter(passport_expiry_date__lt=today)
        elif passport_status == 'EXPIRING_3M':
            qs = qs.filter(
                passport_expiry_date__gte=today,
                passport_expiry_date__lte=today + timedelta(days=90),
            )
        elif passport_status == 'EXPIRING_6M':
            qs = qs.filter(
                passport_expiry_date__gte=today,
                passport_expiry_date__lte=today + timedelta(days=180),
            )
        elif passport_status == 'MISSING':
            qs = qs.filter(Q(passport_number='') | Q(passport_expiry_date__isnull=True))
        elif passport_status == 'VALID':
            qs = qs.filter(
                ~Q(passport_number=''),
                passport_expiry_date__gt=today + timedelta(days=180),
            )

    # Travel & flight filters
    if departure_place:
        qs = qs.filter(departure_place__icontains=departure_place)
    if arrival_place:
        qs = qs.filter(arrival_place__icontains=arrival_place)
    if tentative_departure_date:
        qs = qs.filter(tentative_departure_date=tentative_departure_date)
    if tentative_arrival_date:
        qs = qs.filter(tentative_arrival_date=tentative_arrival_date)

    order_fields = ['-serial_number']
    if travel_alert == 'UPCOMING_DEPARTURE':
        qs = qs.filter(tentative_departure_date__gte=today)
        order_fields = ['tentative_departure_date', '-serial_number']
    elif travel_alert == 'UPCOMING_ARRIVAL':
        qs = qs.filter(tentative_arrival_date__gte=today)
        order_fields = ['tentative_arrival_date', '-serial_number']

    qs = qs.distinct().order_by(*order_fields)
    filters = {
        'q': q,
        'package': package_id,
        'agent': agent_id,
        'room_sharing': room_sharing,
        'booking_date': booking_date,
        'payment_status': payment_status,
        'passport_status': passport_status,
        'departure_place': departure_place,
        'arrival_place': arrival_place,
        'tentative_departure_date': tentative_departure_date,
        'tentative_arrival_date': tentative_arrival_date,
        'travel_alert': travel_alert,
    }
    return qs, filters


def _compute_dashboard_metrics():
    """Aggregate real financial and registration metrics directly from the database."""
    active_bookings = Booking.objects.filter(is_active=True, haji__is_deleted=False)

    agg = active_bookings.aggregate(
        total_booking_amount=Coalesce(Sum('agreement_amount'), Decimal('0.00')),
        total_received=Coalesce(Sum('total_paid'), Decimal('0.00')),
        total_pending=Coalesce(
            Sum(
                Case(
                    When(pending_amount__gt=Decimal('0.00'), then=F('pending_amount')),
                    default=Value(Decimal('0.00')),
                    output_field=DecimalField(max_digits=12, decimal_places=2),
                )
            ),
            Decimal('0.00'),
        ),
    )

    total_registered_hajis = Haji.objects.count()
    fully_paid_count = active_bookings.filter(
        payment_status__in=[Booking.STATUS_FULLY_PAID, Booking.STATUS_OVERPAID]
    ).count()
    partially_paid_count = active_bookings.filter(payment_status=Booking.STATUS_PARTIALLY_PAID).count()
    unpaid_count = active_bookings.filter(payment_status=Booking.STATUS_UNPAID).count()
    total_packages_booked = active_bookings.count()

    # Chart.js: Payment Status Distribution
    overpaid_count = active_bookings.filter(payment_status=Booking.STATUS_OVERPAID).count()
    exact_fully_paid_count = active_bookings.filter(payment_status=Booking.STATUS_FULLY_PAID).count()

    # Chart.js: Monthly Collection Trend (last 6 active months)
    monthly_qs = (
        PaymentTransaction.objects.filter(
            status=PaymentTransaction.STATUS_SUCCESS,
            haji__is_deleted=False,
        )
        .annotate(month=TruncMonth('transaction_date'))
        .values('month')
        .annotate(total=Coalesce(Sum('amount'), Decimal('0.00')))
        .order_by('month')
    )
    monthly_list = list(monthly_qs)[-6:]
    monthly_labels = [item['month'].strftime('%b %Y') for item in monthly_list if item['month']]
    monthly_values = [float(item['total']) for item in monthly_list if item['month']]

    chart_payload = {
        'status_labels': ['Fully Paid', 'Partially Paid', 'Unpaid', 'Overpaid'],
        'status_values': [exact_fully_paid_count, partially_paid_count, unpaid_count, overpaid_count],
        'monthly_labels': monthly_labels,
        'monthly_values': monthly_values,
    }

    today = timezone.localdate()
    alerts = {
        'expired_passports': Haji.objects.filter(passport_expiry_date__lt=today).count(),
        'expiring_3m': Haji.objects.filter(
            passport_expiry_date__gte=today,
            passport_expiry_date__lte=today + timedelta(days=90),
        ).count(),
        'expiring_6m': Haji.objects.filter(
            passport_expiry_date__gte=today,
            passport_expiry_date__lte=today + timedelta(days=180),
        ).count(),
        'missing_passport': Haji.objects.filter(
            Q(passport_number='') | Q(passport_expiry_date__isnull=True)
        ).count(),
        'upcoming_departures': Haji.objects.filter(tentative_departure_date__gte=today).count(),
        'upcoming_arrivals': Haji.objects.filter(tentative_arrival_date__gte=today).count(),
    }

    from agreements.models import ModelAgreement

    active_agrs = ModelAgreement.objects.filter(haji__is_deleted=False)
    agreement_stats = {
        'total': active_agrs.count(),
        'uploaded': active_agrs.filter(status=ModelAgreement.STATUS_UPLOADED).count(),
        'draft': active_agrs.filter(status=ModelAgreement.STATUS_DRAFT).count(),
        'shared': active_agrs.filter(status=ModelAgreement.STATUS_SHARED).count(),
        'revised': active_agrs.filter(status=ModelAgreement.STATUS_REVISED).count(),
        'archived': active_agrs.filter(status=ModelAgreement.STATUS_ARCHIVED).count(),
    }

    active_wk = WelcomeKitHandover.objects.filter(haji__is_deleted=False)
    wk_stats = {
        'pending': Haji.objects.filter(welcome_kit_received=False).count(),
        'otp_requested': active_wk.filter(handover_status=WelcomeKitHandover.STATUS_OTP_REQUESTED).count(),
        'otp_sent': WelcomeKitOTPAttempt.objects.filter(
            haji__is_deleted=False,
            status=WelcomeKitOTPAttempt.STATUS_SENT,
        ).count(),
        'verification_pending': active_wk.filter(handover_status=WelcomeKitHandover.STATUS_VERIFICATION_PENDING).count(),
        'delivered': Haji.objects.filter(welcome_kit_received=True).count(),
        'expired': active_wk.filter(handover_status=WelcomeKitHandover.STATUS_EXPIRED).count(),
        'failed': active_wk.filter(handover_status=WelcomeKitHandover.STATUS_FAILED).count(),
    }

    return {
        'total_registered_hajis': total_registered_hajis,
        'total_booking_amount': agg['total_booking_amount'],
        'total_received': agg['total_received'],
        'total_pending': agg['total_pending'],
        'fully_paid_count': fully_paid_count,
        'partially_paid_count': partially_paid_count,
        'unpaid_count': unpaid_count,
        'total_packages_booked': total_packages_booked,
        'chart_payload': chart_payload,
        'alerts': alerts,
        'agreement_stats': agreement_stats,
        'wk_stats': wk_stats,
    }


def _map_integrity_error_to_form(form, exc):
    """Map database UniqueConstraint violations back to exact user-facing field errors."""
    err_str = str(exc).lower()
    if 'unique_active_haji_contact' in err_str or 'normalized_contact' in err_str:
        form.add_error('contact_number', DUPLICATE_CONTACT_MSG)
    elif 'unique_active_haji_pan_hash' in err_str or 'pan_hash' in err_str:
        form.add_error('pan_number', DUPLICATE_PAN_MSG)
    elif 'unique_active_haji_aadhaar_hash' in err_str or 'aadhaar_hash' in err_str:
        form.add_error('aadhaar_number', DUPLICATE_AADHAAR_MSG)
    elif 'unique_active_haji_passport_hash' in err_str or 'passport_hash' in err_str or 'passport_number' in err_str:
        form.add_error('passport_number', DUPLICATE_PASSPORT_MSG)
    else:
        form.add_error(None, 'A duplicate Haji record conflict was detected. Please verify contact, PAN, Aadhaar, and passport details.')


@login_required
def dashboard_view(request):
    metrics = _compute_dashboard_metrics()
    qs, filters = _build_filtered_haji_queryset(request)
    view_mode = request.GET.get('view', 'cards')
    if view_mode not in ('cards', 'table'):
        view_mode = 'cards'

    per_page = 12 if view_mode == 'cards' else 20
    paginator = Paginator(qs, per_page)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(
        request,
        'dashboard/index.html',
        {
            **metrics,
            'page_obj': page_obj,
            'filters': filters,
            'view_mode': view_mode,
            'packages': Package.objects.order_by('name'),
            'agents': Agent.objects.order_by('-is_active', 'name'),
            'room_sharing_choices': Booking.ROOM_SHARING_CHOICES,
            'payment_status_choices': Booking.PAYMENT_STATUS_CHOICES,
            'active_nav': 'dashboard',
        },
    )


@login_required
def haji_list_view(request):
    qs, filters = _build_filtered_haji_queryset(request)
    view_mode = request.GET.get('view', 'cards')
    if view_mode not in ('cards', 'table'):
        view_mode = 'cards'

    active_nav = 'hajis'
    page_title = 'All Registered Hajis'
    selected_agent = None
    if filters.get('agent'):
        selected_agent = Agent.objects.filter(pk=filters['agent']).first()
        if selected_agent:
            page_title = f'Hajis Assigned to {selected_agent.name} ({selected_agent.agent_id})'

    if filters['payment_status'] == 'PENDING_ALL':
        active_nav = 'pending_payments'
        page_title = 'Pending Payment Hajis'
    elif filters['payment_status'] == 'FULLY_PAID':
        active_nav = 'fully_paid'
        page_title = 'Fully Paid Hajis'
    elif filters.get('passport_status') == 'EXPIRED':
        page_title = 'Alert: Expired Passports'
    elif filters.get('passport_status') == 'EXPIRING_3M':
        page_title = 'Alert: Passports Expiring Within 3 Months'
    elif filters.get('passport_status') == 'EXPIRING_6M':
        page_title = 'Alert: Passports Expiring Within 6 Months'
    elif filters.get('passport_status') == 'MISSING':
        page_title = 'Alert: Missing Passport Information'
    elif filters.get('travel_alert') == 'UPCOMING_DEPARTURE':
        page_title = 'Alert: Upcoming Tentative Departures'
    elif filters.get('travel_alert') == 'UPCOMING_ARRIVAL':
        page_title = 'Alert: Upcoming Tentative Arrivals'

    per_page = 12 if view_mode == 'cards' else 20
    paginator = Paginator(qs, per_page)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(
        request,
        'hajis/haji_list.html',
        {
            'page_obj': page_obj,
            'filters': filters,
            'view_mode': view_mode,
            'page_title': page_title,
            'selected_agent': selected_agent,
            'packages': Package.objects.order_by('name'),
            'agents': Agent.objects.order_by('-is_active', 'name'),
            'room_sharing_choices': Booking.ROOM_SHARING_CHOICES,
            'payment_status_choices': Booking.PAYMENT_STATUS_CHOICES,
            'active_nav': active_nav,
        },
    )


@login_required
def haji_search_ajax(request):
    """JSON AJAX endpoint returning filtered Haji cards/table HTML for debounced search."""
    qs, filters = _build_filtered_haji_queryset(request)
    view_mode = request.GET.get('view', 'cards')
    if view_mode not in ('cards', 'table'):
        view_mode = 'cards'

    per_page = 12 if view_mode == 'cards' else 20
    paginator = Paginator(qs, per_page)
    page_obj = paginator.get_page(request.GET.get('page'))

    template_name = (
        'components/haji_cards_grid.html' if view_mode == 'cards' else 'components/haji_table_rows.html'
    )
    html = render_to_string(template_name, {'page_obj': page_obj, 'filters': filters, 'view_mode': view_mode}, request=request)
    return JsonResponse({
        'html': html,
        'total_count': paginator.count,
    })


def _attach_uploaded_doc(haji, file_obj, doc_type, mime_type, user, title=''):
    if not file_obj:
        return None
    file_obj.seek(0)
    raw_bytes = file_obj.read()
    file_obj.seek(0)
    doc = HajiDocument.objects.create(
        haji=haji,
        document_type=doc_type,
        title=title,
        file=file_obj,
        original_filename=os.path.basename(file_obj.name),
        mime_type=mime_type or 'application/octet-stream',
        file_size=file_obj.size,
        file_sha256=hashlib.sha256(raw_bytes).hexdigest(),
        uploaded_by=user,
    )
    return doc


def _finalize_draft_ocr_docs(haji, draft_key, user):
    """Attach pre-submitted OCR draft documents to the saved Haji and mark extractions staff-verified."""
    now = timezone.now()
    if draft_key:
        draft_docs = list(HajiDocument.objects.filter(draft_key=draft_key, haji__isnull=True))
        for doc in draft_docs:
            doc.haji = haji
            doc.draft_key = ''
            doc.processing_status = (
                HajiDocument.PROC_COMPLETED
                if doc.ocr_status != HajiDocument.OCR_FAILED
                else HajiDocument.PROC_FAILED
            )
            if doc.ocr_status == HajiDocument.OCR_NEEDS_REVIEW:
                doc.ocr_status = HajiDocument.OCR_COMPLETED
            doc.save(update_fields=['haji', 'draft_key', 'processing_status', 'ocr_status'])

        HajiRegistrationDraft.objects.filter(draft_key=draft_key).delete()

    # Mark active pending OCR extractions on all attached docs as verified by this staff user
    pending_exts = DocumentExtraction.objects.filter(
        document__haji=haji,
        is_active=True,
        verification_status=DocumentExtraction.VERIFY_PENDING_REVIEW,
    )
    for ext in pending_exts:
        ext.verification_status = DocumentExtraction.VERIFY_VERIFIED
        ext.verified_by = user
        ext.verified_at = now
        conf = dict(ext.confidence_data or {})
        for k, meta in conf.items():
            if isinstance(meta, dict):
                meta['status'] = 'GREEN'
                meta['verified_by'] = user.display_name
                meta['verified_at'] = now.isoformat()
        ext.confidence_data = conf
        ext.save(update_fields=['verification_status', 'verified_by', 'verified_at', 'confidence_data', 'updated_at'])


@permission_check(lambda u: u.can_manage_hajis, 'You do not have permission to save registration drafts.')
@require_POST
def haji_save_draft_ajax(request):
    """Encrypt and save partial Haji registration inputs & OCR verification state as a resumable draft."""
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'error': 'Invalid draft payload.'}, status=400)

    draft_key = (payload.get('draft_key') or '').strip() or uuid.uuid4().hex
    form_data = payload.get('form_data') or {}
    verification_state = payload.get('verification_state') or {}
    full_name = (form_data.get('full_name') or '').strip()
    surname = (form_data.get('surname') or '').strip()
    title = f'{full_name} {surname}'.strip() or f'Draft {draft_key[:8]}'

    draft, _ = HajiRegistrationDraft.objects.get_or_create(
        draft_key=draft_key,
        defaults={'created_by': request.user},
    )
    draft.title = title[:150]
    draft.verification_state = verification_state if isinstance(verification_state, dict) else {}
    draft.set_form_data(form_data if isinstance(form_data, dict) else {})
    draft.save()

    return JsonResponse({
        'ok': True,
        'draft_key': draft.draft_key,
        'title': draft.title,
        'updated_at': timezone.localtime(draft.updated_at).strftime('%d-%b-%Y %H:%M'),
        'resume_url': f"{request.build_absolute_uri('/').rstrip('/')}/hajis/new/?draft={draft.draft_key}",
    })


@login_required
@require_POST
def haji_validate_unique_ajax(request):
    """CSRF-protected real-time field normalization & uniqueness validation endpoint."""
    if not request.user.can_manage_hajis:
        return JsonResponse({'valid': False, 'message': 'Permission denied.'}, status=403)

    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
        except (ValueError, UnicodeDecodeError):
            payload = {}
    else:
        payload = request.POST

    field = (payload.get('field') or '').strip()
    value = (payload.get('value') or '').strip()
    country = (payload.get('country') or 'India').strip() or 'India'
    haji_id = payload.get('haji_id')

    if not value:
        return JsonResponse({'valid': True, 'field': field, 'message': ''})

    qs = Haji.objects.all()
    if haji_id:
        try:
            qs = qs.exclude(pk=int(haji_id))
        except (TypeError, ValueError):
            pass

    try:
        if field == 'contact_number':
            norm = normalize_phone_number(value, default_country=country)
            if qs.filter(normalized_contact=norm).exists():
                return JsonResponse({'valid': False, 'field': field, 'message': DUPLICATE_CONTACT_MSG})
        elif field == 'pan_number':
            norm = normalize_pan(value)
            pan_h = compute_sensitive_hash(norm)
            if qs.filter(Q(pan_hash=pan_h) | Q(pan_number__iexact=norm)).exists():
                return JsonResponse({'valid': False, 'field': field, 'message': DUPLICATE_PAN_MSG})
        elif field == 'aadhaar_number':
            norm = normalize_aadhaar(value)
            aadhaar_h = compute_sensitive_hash(norm)
            if qs.filter(aadhaar_hash=aadhaar_h).exists():
                return JsonResponse({'valid': False, 'field': field, 'message': DUPLICATE_AADHAAR_MSG})
        elif field == 'passport_number':
            norm = normalize_passport(value, country=country)
            p_hash = compute_sensitive_hash(norm)
            if qs.filter(Q(passport_hash=p_hash) | Q(passport_number__iexact=norm)).exists():
                return JsonResponse({'valid': False, 'field': field, 'message': DUPLICATE_PASSPORT_MSG})
        else:
            return JsonResponse({'valid': False, 'field': field, 'message': 'Unsupported validation field.'}, status=400)
    except ValidationError as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        return JsonResponse({'valid': False, 'field': field, 'message': msg})

    return JsonResponse({'valid': True, 'field': field, 'message': 'Verified unique'})


@permission_check(lambda u: u.can_manage_hajis, 'You do not have permission to register new Hajis.')
def haji_create_view(request):
    requested_draft = (request.GET.get('draft') or '').strip()
    draft_obj = None
    initial_data = None
    if requested_draft and request.method == 'GET':
        draft_obj = HajiRegistrationDraft.objects.filter(
            draft_key=requested_draft, created_by=request.user
        ).first()
        if draft_obj:
            initial_data = draft_obj.get_form_data()
            initial_data['draft_key'] = draft_obj.draft_key
            initial_data['ocr_verification_json'] = json.dumps(draft_obj.verification_state or {})

    draft_key = (
        (request.POST.get('draft_key') or '').strip()
        or (draft_obj.draft_key if draft_obj else '')
        or uuid.uuid4().hex
    )
    if initial_data is None and request.method == 'GET':
        initial_data = {'draft_key': draft_key}

    form = HajiRegistrationForm(
        request.POST or None,
        request.FILES or None,
        initial=initial_data,
        user=request.user,
    )
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        try:
            tenant = get_current_tenant()
            enforce_haji_quota(tenant)
            incoming_bytes = sum(
                cd[f].size
                for f in (
                    'photo',
                    'passport_document',
                    'pan_document',
                    'aadhaar_document',
                    'aadhaar_front_document',
                    'aadhaar_back_document',
                    'vaccination_certificate',
                    'payment_receipt_document',
                    'other_document',
                )
                if cd.get(f)
            )
            if incoming_bytes:
                enforce_storage_quota(tenant, incoming_bytes=incoming_bytes)
        except ValidationError as exc:
            form.add_error(None, exc.message if hasattr(exc, 'message') else str(exc))
            packages_json = {str(p.pk): str(p.standard_rate) for p in Package.objects.all()}
            draft_docs = [
                _serialize_ocr_status(d, request.user)
                for d in HajiDocument.objects.filter(draft_key=draft_key, haji__isnull=True).order_by('id')
            ]
            return render(
                request,
                'hajis/haji_form.html',
                {
                    'form': form,
                    'page_title': 'Register New Haji',
                    'is_edit': False,
                    'draft_key': draft_key,
                    'ocr_docs_json': json.dumps(draft_docs),
                    'saved_drafts': HajiRegistrationDraft.objects.filter(created_by=request.user)[:5],
                    'packages_rates_json': json.dumps(packages_json),
                    'active_nav': 'add_haji',
                },
            )

        try:
            with transaction.atomic():
                haji = Haji.objects.create(
                    photo=cd.get('photo'),
                    full_name=cd['full_name'].strip(),
                    given_name=(cd.get('given_name') or '').strip(),
                    surname=cd['surname'].strip(),
                    date_of_birth=cd.get('date_of_birth'),
                    aadhaar_year_of_birth=(cd.get('aadhaar_year_of_birth') or '').strip(),
                    place_of_birth=(cd.get('place_of_birth') or '').strip(),
                    gender=(cd.get('gender') or '').strip(),
                    nationality=(cd.get('nationality') or '').strip(),
                    father_name=(cd.get('father_name') or '').strip(),
                    parent_spouse_name=(cd.get('parent_spouse_name') or '').strip(),
                    contact_number=cd['contact_number'].strip(),
                    emergency_contact_number=cd.get('emergency_contact_number', '').strip(),
                    email=(cd.get('email') or '').strip(),
                    house_number=(cd.get('house_number') or '').strip(),
                    floor_number=(cd.get('floor_number') or '').strip(),
                    street_building=(cd.get('street_building') or '').strip(),
                    area_locality=(cd.get('area_locality') or '').strip(),
                    city=(cd.get('city') or '').strip(),
                    district=(cd.get('district') or '').strip(),
                    state=(cd.get('state') or '').strip(),
                    pin_code=(cd.get('pin_code') or '').strip(),
                    country=(cd.get('country') or 'India').strip(),
                    passport_number=cd.get('passport_number', ''),
                    passport_issue_date=cd.get('passport_issue_date'),
                    passport_issue_place=(cd.get('passport_issue_place') or '').strip(),
                    passport_expiry_date=cd.get('passport_expiry_date'),
                    pan_number=cd.get('pan_number', ''),
                    pan_holder_name=(cd.get('pan_holder_name') or '').strip(),
                    pan_father_name=(cd.get('pan_father_name') or '').strip(),
                    pan_dob=cd.get('pan_dob'),
                    pan_verification_status=(cd.get('pan_verification_status') or '').strip(),
                    aadhaar_number=cd.get('aadhaar_number', ''),
                    aadhaar_holder_name=(cd.get('aadhaar_holder_name') or '').strip(),
                    aadhaar_dob=cd.get('aadhaar_dob'),
                    aadhaar_gender=(cd.get('aadhaar_gender') or '').strip(),
                    aadhaar_address=(cd.get('aadhaar_address') or '').strip(),
                    aadhaar_verification_status=(cd.get('aadhaar_verification_status') or '').strip(),
                    departure_place=(cd.get('departure_place') or '').strip(),
                    arrival_place=(cd.get('arrival_place') or '').strip(),
                    tentative_departure_date=cd.get('tentative_departure_date'),
                    tentative_arrival_date=cd.get('tentative_arrival_date'),
                    aadhaar_linked_status=cd.get('aadhaar_linked_status') or Haji.VERIFY_PENDING,
                    pan_linked_status=cd.get('pan_linked_status') or Haji.VERIFY_PENDING,
                    is_vaccinated=bool(cd.get('is_vaccinated')),
                    vaccination_date=cd.get('vaccination_date'),
                    vaccination_remarks=(cd.get('vaccination_remarks') or '').strip(),
                    welcome_kit_received=False,
                    welcome_kit_date=None,
                    welcome_kit_handed_by='',
                    welcome_kit_remarks=(cd.get('welcome_kit_remarks') or '').strip(),
                    created_by=request.user,
                    updated_by=request.user,
                )

                pkg = cd['package']
                agent = cd.get('agent')
                booking = Booking.objects.create(
                    haji=haji,
                    package=pkg,
                    agent=agent,
                    agent_assigned_at=timezone.now() if agent else None,
                    package_name_snapshot=pkg.name,
                    package_rate_snapshot=cd['package_rate'],
                    agreement_amount=cd['agreement_amount'],
                    room_sharing=cd['room_sharing'],
                    booking_date=cd['booking_date'],
                    booking_remarks=cd.get('booking_remarks', '').strip(),
                    created_by=request.user,
                    updated_by=request.user,
                )
                booking.recalculate_financials()

                # Save manually uploaded supporting documents in private vault
                doc_map = [
                    ('passport_document', HajiDocument.TYPE_PASSPORT),
                    ('pan_document', HajiDocument.TYPE_PAN_CARD),
                    ('aadhaar_document', HajiDocument.TYPE_AADHAAR),
                    ('aadhaar_front_document', HajiDocument.TYPE_AADHAAR_FRONT),
                    ('aadhaar_back_document', HajiDocument.TYPE_AADHAAR_BACK),
                    ('vaccination_certificate', HajiDocument.TYPE_VACCINATION),
                    ('payment_receipt_document', HajiDocument.TYPE_PAYMENT_RECEIPT),
                    ('other_document', HajiDocument.TYPE_OTHER),
                ]
                for field_name, doc_type in doc_map:
                    if cd.get(field_name):
                        _attach_uploaded_doc(
                            haji,
                            cd[field_name],
                            doc_type,
                            form.verified_mimes.get(field_name),
                            request.user,
                        )
                _finalize_draft_ocr_docs(haji, cd.get('draft_key') or draft_key, request.user)
        except IntegrityError as exc:
            _map_integrity_error_to_form(form, exc)
        else:
            agent_label = f'{agent.name} ({agent.agent_id})' if agent else 'Not Assigned'
            log_audit_event(
                action='CREATE',
                model_name='Haji',
                object_id=haji.pk,
                object_repr=str(haji),
                notes=(
                    f'Agent: {agent_label}, '
                    f'Package: {pkg.name}, Agreement: {booking.agreement_amount}'
                ),
                request=request,
            )
            messages.success(
                request,
                f'Haji {haji.display_name} ({haji.formatted_serial}) registered successfully.',
            )
            return redirect('hajis:detail', pk=haji.pk)

    packages_json = {
        str(p.pk): str(p.standard_rate) for p in Package.objects.all()
    }
    draft_docs = [
        _serialize_ocr_status(d, request.user)
        for d in HajiDocument.objects.filter(draft_key=draft_key, haji__isnull=True).order_by('id')
    ]
    return render(
        request,
        'hajis/haji_form.html',
        {
            'form': form,
            'page_title': 'Register New Haji',
            'is_edit': False,
            'draft_key': draft_key,
            'ocr_docs_json': json.dumps(draft_docs),
            'saved_drafts': HajiRegistrationDraft.objects.filter(created_by=request.user)[:5],
            'packages_rates_json': json.dumps(packages_json),
            'active_nav': 'add_haji',
        },
    )


@permission_check(lambda u: u.can_manage_hajis, 'You do not have permission to edit Haji profiles.')
def haji_edit_view(request, pk):
    haji = get_object_or_404(Haji, pk=pk)
    primary_booking = haji.primary_booking
    old_agent = primary_booking.agent if (primary_booking and primary_booking.agent_id) else None
    old_haji_data = {
        'full_name': haji.full_name,
        'surname': haji.surname,
        'date_of_birth': haji.date_of_birth,
        'place_of_birth': haji.place_of_birth,
        'contact_number': haji.contact_number,
        'emergency_contact_number': haji.emergency_contact_number,
        'email': haji.email,
        'house_number': haji.house_number,
        'floor_number': haji.floor_number,
        'street_building': haji.street_building,
        'area_locality': haji.area_locality,
        'city': haji.city,
        'state': haji.state,
        'pin_code': haji.pin_code,
        'country': haji.country,
        'passport_number': haji.passport_number,
        'passport_issue_date': haji.passport_issue_date,
        'passport_issue_place': haji.passport_issue_place,
        'passport_expiry_date': haji.passport_expiry_date,
        'pan_number': haji.pan_number,
        'aadhaar_number': haji.aadhaar_number,
        'departure_place': haji.departure_place,
        'arrival_place': haji.arrival_place,
        'tentative_departure_date': haji.tentative_departure_date,
        'tentative_arrival_date': haji.tentative_arrival_date,
        'aadhaar_linked_status': haji.aadhaar_linked_status,
        'pan_linked_status': haji.pan_linked_status,
        'is_vaccinated': haji.is_vaccinated,
        'vaccination_date': haji.vaccination_date,
        'welcome_kit_received': haji.welcome_kit_received,
        'welcome_kit_date': haji.welcome_kit_date,
        'welcome_kit_handed_by': haji.welcome_kit_handed_by,
    }

    form = HajiRegistrationForm(
        request.POST or None,
        request.FILES or None,
        haji_instance=haji,
        booking_instance=primary_booking,
        user=request.user,
    )
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        try:
            with transaction.atomic():
                if cd.get('photo'):
                    haji.photo = cd['photo']
                haji.full_name = cd['full_name'].strip()
                haji.given_name = (cd.get('given_name') or '').strip()
                haji.surname = cd['surname'].strip()
                haji.date_of_birth = cd.get('date_of_birth')
                haji.aadhaar_year_of_birth = (cd.get('aadhaar_year_of_birth') or '').strip()
                haji.place_of_birth = (cd.get('place_of_birth') or '').strip()
                haji.gender = (cd.get('gender') or '').strip()
                haji.nationality = (cd.get('nationality') or '').strip()
                haji.father_name = (cd.get('father_name') or '').strip()
                haji.parent_spouse_name = (cd.get('parent_spouse_name') or '').strip()
                haji.contact_number = cd['contact_number'].strip()
                haji.emergency_contact_number = cd.get('emergency_contact_number', '').strip()
                haji.email = (cd.get('email') or '').strip()
                haji.house_number = (cd.get('house_number') or '').strip()
                haji.floor_number = (cd.get('floor_number') or '').strip()
                haji.street_building = (cd.get('street_building') or '').strip()
                haji.area_locality = (cd.get('area_locality') or '').strip()
                haji.city = (cd.get('city') or '').strip()
                haji.district = (cd.get('district') or '').strip()
                haji.state = (cd.get('state') or '').strip()
                haji.pin_code = (cd.get('pin_code') or '').strip()
                haji.country = (cd.get('country') or 'India').strip()
                haji.passport_number = cd.get('passport_number', '')
                haji.passport_issue_date = cd.get('passport_issue_date')
                haji.passport_issue_place = (cd.get('passport_issue_place') or '').strip()
                haji.passport_expiry_date = cd.get('passport_expiry_date')
                haji.pan_number = cd.get('pan_number', '')
                haji.pan_holder_name = (cd.get('pan_holder_name') or '').strip()
                haji.pan_father_name = (cd.get('pan_father_name') or '').strip()
                haji.pan_dob = cd.get('pan_dob')
                haji.pan_verification_status = (cd.get('pan_verification_status') or '').strip()
                haji.aadhaar_number = cd.get('aadhaar_number', '')
                haji.aadhaar_holder_name = (cd.get('aadhaar_holder_name') or '').strip()
                haji.aadhaar_dob = cd.get('aadhaar_dob')
                haji.aadhaar_gender = (cd.get('aadhaar_gender') or '').strip()
                haji.aadhaar_address = (cd.get('aadhaar_address') or '').strip()
                haji.aadhaar_verification_status = (cd.get('aadhaar_verification_status') or '').strip()
                haji.departure_place = (cd.get('departure_place') or '').strip()
                haji.arrival_place = (cd.get('arrival_place') or '').strip()
                haji.tentative_departure_date = cd.get('tentative_departure_date')
                haji.tentative_arrival_date = cd.get('tentative_arrival_date')
                if cd.get('aadhaar_linked_status'):
                    haji.aadhaar_linked_status = cd['aadhaar_linked_status']
                if cd.get('pan_linked_status'):
                    haji.pan_linked_status = cd['pan_linked_status']
                haji.is_vaccinated = bool(cd.get('is_vaccinated'))
                haji.vaccination_date = cd.get('vaccination_date')
                haji.vaccination_remarks = (cd.get('vaccination_remarks') or '').strip()
                # Never mark Welcome Kit delivered from profile edit without OTP / Admin exception
                if not haji.welcome_kit_received:
                    haji.welcome_kit_remarks = (cd.get('welcome_kit_remarks') or '').strip()
                else:
                    haji.welcome_kit_remarks = (cd.get('welcome_kit_remarks') or '').strip()
                haji.updated_by = request.user
                haji.save()

                selected_agent = cd.get('agent')
                if primary_booking and cd.get('package'):
                    locked_booking = Booking.objects.select_for_update().get(pk=primary_booking.pk)
                    locked_booking.package = cd['package']
                    locked_booking.package_name_snapshot = cd['package'].name
                    locked_booking.package_rate_snapshot = cd['package_rate']
                    locked_booking.agreement_amount = cd['agreement_amount']
                    locked_booking.room_sharing = cd['room_sharing']
                    locked_booking.booking_date = cd['booking_date']
                    locked_booking.booking_remarks = cd.get('booking_remarks', '').strip()
                    if selected_agent is None:
                        locked_booking.agent = None
                        locked_booking.agent_assigned_at = None
                    elif selected_agent.pk != locked_booking.agent_id:
                        locked_booking.agent = selected_agent
                        locked_booking.agent_assigned_at = timezone.now()
                    elif not locked_booking.agent_assigned_at:
                        locked_booking.agent_assigned_at = timezone.now()
                    locked_booking.updated_by = request.user
                    locked_booking.save()
                    locked_booking.recalculate_financials()
                elif not primary_booking and cd.get('package'):
                    new_booking = Booking.objects.create(
                        haji=haji,
                        package=cd['package'],
                        agent=selected_agent,
                        agent_assigned_at=timezone.now() if selected_agent else None,
                        package_name_snapshot=cd['package'].name,
                        package_rate_snapshot=cd['package_rate'] or cd['package'].standard_rate,
                        agreement_amount=cd['agreement_amount'] or cd['package'].standard_rate,
                        room_sharing=cd['room_sharing'] or '4 Sharing (Quad)',
                        booking_date=cd['booking_date'],
                        booking_remarks=cd.get('booking_remarks', '').strip(),
                        created_by=request.user,
                        updated_by=request.user,
                    )
                    new_booking.recalculate_financials()

                doc_map = [
                    ('passport_document', HajiDocument.TYPE_PASSPORT),
                    ('pan_document', HajiDocument.TYPE_PAN_CARD),
                    ('aadhaar_document', HajiDocument.TYPE_AADHAAR),
                    ('aadhaar_front_document', HajiDocument.TYPE_AADHAAR_FRONT),
                    ('aadhaar_back_document', HajiDocument.TYPE_AADHAAR_BACK),
                    ('vaccination_certificate', HajiDocument.TYPE_VACCINATION),
                    ('payment_receipt_document', HajiDocument.TYPE_PAYMENT_RECEIPT),
                    ('other_document', HajiDocument.TYPE_OTHER),
                ]
                for field_name, doc_type in doc_map:
                    if cd.get(field_name):
                        _attach_uploaded_doc(
                            haji,
                            cd[field_name],
                            doc_type,
                            form.verified_mimes.get(field_name),
                            request.user,
                        )
                _finalize_draft_ocr_docs(haji, cd.get('draft_key') or '', request.user)
        except IntegrityError as exc:
            _map_integrity_error_to_form(form, exc)
        else:
            changes = compute_model_diff(
                haji,
                old_haji_data,
                list(old_haji_data.keys()),
            )
            new_agent = cd.get('agent')
            if (old_agent.pk if old_agent else None) != (new_agent.pk if new_agent else None):
                changes['agent'] = {
                    'from': str(old_agent) if old_agent else '',
                    'to': str(new_agent) if new_agent else '',
                }
            log_audit_event(
                action='UPDATE',
                model_name='Haji',
                object_id=haji.pk,
                object_repr=str(haji),
                changes=changes,
                request=request,
            )
            messages.success(request, f'Haji profile for {haji.display_name} updated successfully.')
            return redirect('hajis:detail', pk=haji.pk)

    packages_json = {
        str(p.pk): str(p.standard_rate) for p in Package.objects.all()
    }
    existing_ocr_docs = [
        _serialize_ocr_status(d, request.user)
        for d in haji.documents.filter(document_type__in=HajiDocument.OCR_DOCUMENT_TYPES).order_by('id')
    ]
    return render(
        request,
        'hajis/haji_form.html',
        {
            'form': form,
            'haji': haji,
            'booking': primary_booking,
            'page_title': f'Edit Haji: {haji.display_name}',
            'is_edit': True,
            'draft_key': '',
            'ocr_docs_json': json.dumps(existing_ocr_docs),
            'packages_rates_json': json.dumps(packages_json),
            'active_nav': 'hajis',
        },
    )


@login_required
def haji_detail_view(request, pk):
    haji = get_object_or_404(
        Haji.objects.prefetch_related(
            Prefetch(
                'bookings',
                queryset=Booking.objects.filter(is_active=True).select_related('package', 'agent').order_by('-booking_date', '-id'),
            ),
            Prefetch(
                'documents',
                queryset=HajiDocument.objects.select_related('uploaded_by')
                .prefetch_related('extractions', 'extractions__verified_by')
                .order_by('-uploaded_at'),
            ),
            'visas',
            'flight_tickets',
            'insurance_policies',
        ),
        pk=pk,
    )
    bookings = list(haji.bookings.all())
    primary_booking = bookings[0] if bookings else None

    # Aggregate totals across active bookings for this Haji
    total_agreement = sum((b.agreement_amount for b in bookings), Decimal('0.00'))
    total_paid = sum((b.total_paid for b in bookings), Decimal('0.00'))
    total_pending = total_agreement - total_paid

    transactions = (
        haji.transactions.select_related('booking', 'receipt', 'created_by', 'reversed_by')
        .order_by('transaction_date', 'sr_no')
    )

    # Filter visible documents according to user's role authorization
    all_docs = list(haji.documents.all())
    visible_docs = [d for d in all_docs if request.user.can_access_document_type(d.document_type)]

    doc_form = HajiDocumentUploadForm()
    if not request.user.can_upload_identity_docs:
        restricted_choices = [(HajiDocument.TYPE_PAYMENT_RECEIPT, 'Payment Receipt')]
        if request.user.can_manage_operations:
            restricted_choices.extend([
                (HajiDocument.TYPE_VISA, 'Visa Document'),
                (HajiDocument.TYPE_FLIGHT_TICKET, 'Flight Ticket'),
                (HajiDocument.TYPE_INSURANCE, 'Travel Insurance Certificate'),
                (HajiDocument.TYPE_VACCINATION, 'Vaccination Certificate'),
            ])
        doc_form.fields['document_type'].choices = restricted_choices

    travel_form = HajiTravelUpdateForm(instance=haji)
    checklist_form = HajiChecklistUpdateForm(instance=haji)
    agreements = list(haji.agreements.select_related('uploaded_by').order_by('-created_at'))
    visas = list(haji.visas.select_related('confirmed_by', 'source_document').order_by('-created_at'))
    flight_tickets = list(haji.flight_tickets.select_related('confirmed_by', 'source_document').order_by('-created_at'))
    insurance_policies = list(haji.insurance_policies.select_related('confirmed_by', 'source_document').order_by('-created_at'))
    wk_handover = get_or_init_handover(haji)
    wk_audit_logs = list(haji.welcome_kit_audit_logs.select_related('actor', 'otp_attempt').order_by('-created_at')[:25])
    wk_active_attempt = (
        haji.welcome_kit_otp_attempts.filter(
            status=WelcomeKitOTPAttempt.STATUS_SENT,
            is_consumed=False,
            expires_at__gt=timezone.now(),
        )
        .order_by('-requested_at', '-id')
        .first()
    )
    wk_otp_config = CompanySettings.get_solo()
    wk_masked_mobile = mask_mobile_number(haji.contact_number or '')

    return render(
        request,
        'hajis/haji_detail.html',
        {
            'haji': haji,
            'bookings': bookings,
            'primary_booking': primary_booking,
            'assigned_agent': primary_booking.agent if (primary_booking and primary_booking.agent_id) else None,
            'total_agreement': total_agreement,
            'total_paid': total_paid,
            'total_pending': total_pending,
            'transactions': transactions,
            'documents': visible_docs,
            'agreements': agreements,
            'visas': visas,
            'flight_tickets': flight_tickets,
            'insurance_policies': insurance_policies,
            'wk_handover': wk_handover,
            'wk_audit_logs': wk_audit_logs,
            'wk_active_attempt': wk_active_attempt,
            'wk_otp_config': wk_otp_config,
            'wk_masked_mobile': wk_masked_mobile,
            'doc_form': doc_form,
            'travel_form': travel_form,
            'checklist_form': checklist_form,
            'active_nav': 'hajis',
        },
    )


@permission_check(lambda u: u.can_manage_operations, 'You do not have permission to update travel details.')
@require_POST
def haji_travel_update_view(request, pk):
    haji = get_object_or_404(Haji, pk=pk)
    old_data = {
        'departure_place': haji.departure_place,
        'arrival_place': haji.arrival_place,
        'tentative_departure_date': haji.tentative_departure_date,
        'tentative_arrival_date': haji.tentative_arrival_date,
    }
    form = HajiTravelUpdateForm(request.POST, instance=haji)
    if form.is_valid():
        updated = form.save(commit=False)
        updated.updated_by = request.user
        updated.save()
        changes = compute_model_diff(updated, old_data, list(old_data.keys()))
        log_audit_event(
            action='UPDATE',
            model_name='Haji',
            object_id=updated.pk,
            object_repr=str(updated),
            changes=changes,
            notes='Updated tentative travel & departure schedule.',
            request=request,
        )
        messages.success(request, 'Tentative travel & departure information updated.')
    else:
        for err_list in form.errors.values():
            for err in err_list:
                messages.error(request, err)
    return redirect('hajis:detail', pk=haji.pk)


@permission_check(lambda u: u.can_manage_operations, 'You do not have permission to update verification checklist.')
@require_POST
def haji_checklist_update_view(request, pk):
    haji = get_object_or_404(Haji, pk=pk)
    # Never allow bypassing OTP verification via manual checklist POST
    raw_kit = str(request.POST.get('welcome_kit_received', '')).strip().lower()
    if raw_kit in ('on', 'true', '1', 'yes') and not haji.welcome_kit_received:
        messages.error(
            request,
            'Welcome Kit handover cannot be marked manually. Send and verify the Haji OTP first (or use Admin Exception).',
        )
        return redirect('hajis:detail', pk=haji.pk)

    old_data = {
        'aadhaar_linked_status': haji.aadhaar_linked_status,
        'pan_linked_status': haji.pan_linked_status,
        'is_vaccinated': haji.is_vaccinated,
        'vaccination_date': haji.vaccination_date,
    }
    form = HajiChecklistUpdateForm(request.POST, request.FILES, instance=haji)
    if form.is_valid():
        cert = form.cleaned_data.get('vaccination_certificate')
        if cert:
            try:
                enforce_storage_quota(get_current_tenant(), incoming_bytes=cert.size)
            except ValidationError as exc:
                messages.error(request, exc.message if hasattr(exc, 'message') else str(exc))
                return redirect('hajis:detail', pk=haji.pk)

        updated = form.save(commit=False)
        # Only Booking/Manager/Admin may alter Aadhaar/PAN verification if Operations staff shouldn't? Wait: prompt says authorized staff; we keep all checklist fields editable for can_manage_operations, or preserve Aadhaar/PAN for can_view_sensitive_identity if needed. Let's allow can_manage_operations for checklist!
        updated.updated_by = request.user
        updated.save()

        if cert:
            _attach_uploaded_doc(
                updated,
                cert,
                HajiDocument.TYPE_VACCINATION,
                form.cleaned_data.get('cert_mime'),
                request.user,
                title='Haji Vaccination Certificate',
            )

        changes = compute_model_diff(updated, old_data, list(old_data.keys()))
        log_audit_event(
            action='UPDATE',
            model_name='Haji',
            object_id=updated.pk,
            object_repr=str(updated),
            changes=changes,
            notes='Updated document verification & operational checklist.',
            request=request,
        )
        messages.success(request, 'Document verification & operational checklist updated.')
    else:
        for err_list in form.errors.values():
            for err in err_list:
                messages.error(request, err)
    return redirect('hajis:detail', pk=haji.pk)


def _build_haji_directory_export_data(request):
    qs, _ = _build_filtered_haji_queryset(request)
    can_sensitive = request.user.can_view_sensitive_identity
    headers = [
        'Serial No',
        'Full Name',
        'Surname',
        'DOB',
        'Place of Birth',
        'Contact',
        'Email',
        'House No',
        'Floor',
        'Street / Building',
        'Area / Locality',
        'City',
        'State',
        'PIN Code',
        'Country',
        'Passport No',
        'Issue Date',
        'Issue Place',
        'Expiry Date',
        'Departure Place',
        'Arrival Place',
        'Tentative Departure',
        'Tentative Arrival',
        'Aadhaar Linked',
        'PAN Linked',
        'Vaccinated',
        'Welcome Kit',
        'Package',
        'Agreement (Rs.)',
        'Paid (Rs.)',
        'Pending (Rs.)',
        'Status',
        'Assigned Agent',
        'Agent Contact',
    ]
    rows = []
    for h in qs:
        b = h.primary_booking
        agent = b.agent if (b and b.agent_id) else None
        rows.append([
            h.formatted_serial,
            h.full_name,
            h.surname,
            h.date_of_birth.strftime('%d-%m-%Y') if (can_sensitive and h.date_of_birth) else ('Restricted' if not can_sensitive else '—'),
            h.place_of_birth if can_sensitive else 'Restricted',
            h.contact_number,
            (h.email or '—') if can_sensitive else 'Restricted',
            (h.house_number or '—') if can_sensitive else 'Restricted',
            (h.floor_number or '—') if can_sensitive else 'Restricted',
            (h.street_building or '—') if can_sensitive else 'Restricted',
            (h.area_locality or '—') if can_sensitive else 'Restricted',
            (h.city or '—') if can_sensitive else 'Restricted',
            (h.state or '—') if can_sensitive else 'Restricted',
            (h.pin_code or '—') if can_sensitive else 'Restricted',
            (h.country or '—') if can_sensitive else 'Restricted',
            (h.passport_number or '—') if can_sensitive else h.masked_passport,
            h.passport_issue_date.strftime('%d-%m-%Y') if (can_sensitive and h.passport_issue_date) else ('Restricted' if not can_sensitive else '—'),
            (h.passport_issue_place or '—') if can_sensitive else 'Restricted',
            h.passport_expiry_date.strftime('%d-%m-%Y') if (can_sensitive and h.passport_expiry_date) else ('Restricted' if not can_sensitive else '—'),
            h.departure_place or '—',
            h.arrival_place or '—',
            h.tentative_departure_date.strftime('%d-%m-%Y') if h.tentative_departure_date else '—',
            h.tentative_arrival_date.strftime('%d-%m-%Y') if h.tentative_arrival_date else '—',
            h.get_aadhaar_linked_status_display(),
            h.get_pan_linked_status_display(),
            'Yes' if h.is_vaccinated else 'No',
            'Received' if h.welcome_kit_received else 'Pending',
            b.package_name_snapshot if b else '—',
            b.agreement_amount if b else Decimal('0.00'),
            b.total_paid if b else Decimal('0.00'),
            b.pending_amount if b else Decimal('0.00'),
            b.get_payment_status_display() if b else 'No Booking',
            f'{agent.name} ({agent.agent_id})' if agent else '—',
            agent.contact_number if agent else '—',
        ])
    return headers, rows


@login_required
def haji_export_excel_view(request):
    headers, rows = _build_haji_directory_export_data(request)
    slug = get_current_tenant_slug() or 'crm'
    return build_excel_response(
        f'{slug}_haji_directory',
        'Haji Directory',
        headers,
        rows,
        request=request,
    )


@login_required
def haji_export_pdf_view(request):
    headers, rows = _build_haji_directory_export_data(request)
    # Compact PDF column subset: Serial, Full Name, Surname, Contact, City, PIN, Passport, Expiry, Dep, Arr, Aadhaar/Vacc, Package, Agreed, Pending, Status
    compact_indices = [0, 1, 2, 5, 10, 12, 14, 17, 18, 19, 24, 26, 27, 29, 30]
    pdf_headers = [headers[i] for i in compact_indices]
    pdf_rows = [[r[i] for i in compact_indices] for r in rows]
    slug = get_current_tenant_slug() or 'crm'
    return build_pdf_response(
        f'{slug}_haji_directory',
        'Haji Directory (Address, Passport, Travel & Verification)',
        pdf_headers,
        pdf_rows,
        request=request,
    )


@login_required
@xframe_options_sameorigin
def haji_profile_pdf_view(request, pk):
    """Generate official branded Haji Complete Profile PDF."""
    haji = get_object_or_404(
        Haji.objects.prefetch_related(
            Prefetch(
                'bookings',
                queryset=Booking.objects.filter(is_active=True).select_related('package', 'agent').order_by('-booking_date', '-id'),
            )
        ),
        pk=pk,
    )
    from reports.pdf_documents import build_haji_profile_pdf_bytes

    pdf_bytes = build_haji_profile_pdf_bytes(haji, request.user, doc_mode='profile')
    disposition = 'attachment' if request.GET.get('download') == '1' else 'inline'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'{disposition}; filename="{haji.formatted_serial}_profile.pdf"'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@login_required
@xframe_options_sameorigin
def haji_registration_pdf_view(request, pk):
    """Generate official branded Haji Registration Details PDF."""
    haji = get_object_or_404(Haji, pk=pk)
    from reports.pdf_documents import build_haji_profile_pdf_bytes

    pdf_bytes = build_haji_profile_pdf_bytes(haji, request.user, doc_mode='registration')
    disposition = 'attachment' if request.GET.get('download') == '1' else 'inline'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'{disposition}; filename="{haji.formatted_serial}_registration.pdf"'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@login_required
@xframe_options_sameorigin
def haji_statement_pdf_view(request, pk):
    """Generate official branded Payment Statement PDF for a Haji."""
    haji = get_object_or_404(Haji, pk=pk)
    from reports.pdf_documents import build_haji_statement_pdf_bytes

    pdf_bytes = build_haji_statement_pdf_bytes(haji, request.user, outstanding_only=False)
    disposition = 'attachment' if request.GET.get('download') == '1' else 'inline'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'{disposition}; filename="{haji.formatted_serial}_payment_statement.pdf"'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@login_required
@xframe_options_sameorigin
def haji_outstanding_pdf_view(request, pk):
    """Generate official branded Outstanding Balance Statement PDF for a Haji."""
    haji = get_object_or_404(Haji, pk=pk)
    from reports.pdf_documents import build_haji_statement_pdf_bytes

    pdf_bytes = build_haji_statement_pdf_bytes(haji, request.user, outstanding_only=True)
    disposition = 'attachment' if request.GET.get('download') == '1' else 'inline'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'{disposition}; filename="{haji.formatted_serial}_outstanding_balance.pdf"'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@login_required
def haji_pdf_preview_view(request, pk, doc_kind):
    """Open any Haji PDF document inside the in-CRM PDF.js responsive previewer."""
    haji = get_object_or_404(Haji, pk=pk)
    url_map = {
        'profile': ('Haji Complete Profile PDF', reverse('hajis:profile_pdf', kwargs={'pk': haji.pk})),
        'registration': ('Haji Registration Details PDF', reverse('hajis:registration_pdf', kwargs={'pk': haji.pk})),
        'statement': ('Official Payment Statement PDF', reverse('hajis:statement_pdf', kwargs={'pk': haji.pk})),
        'outstanding': ('Outstanding Balance Statement PDF', reverse('hajis:outstanding_pdf', kwargs={'pk': haji.pk})),
    }
    title, pdf_url = url_map.get(doc_kind, url_map['profile'])
    return render(
        request,
        'shared/pdf_viewer.html',
        {
            'doc_title': f'{title} — {haji.display_name}',
            'doc_subtitle': f'Registration ID: {haji.formatted_serial} | Mobile: {haji.contact_number}',
            'pdf_url': pdf_url,
            'download_url': f'{pdf_url}?download=1',
            'back_url': reverse('hajis:detail', kwargs={'pk': haji.pk}),
            'active_nav': 'hajis',
        },
    )


@login_required
def haji_print_view(request, pk):
    haji = get_object_or_404(
        Haji.objects.prefetch_related(
            Prefetch(
                'bookings',
                queryset=Booking.objects.filter(is_active=True).select_related('package', 'agent').order_by('-booking_date', '-id'),
            )
        ),
        pk=pk,
    )
    bookings = list(haji.bookings.all())
    primary_booking = bookings[0] if bookings else None
    total_agreement = sum((b.agreement_amount for b in bookings), Decimal('0.00'))
    total_paid = sum((b.total_paid for b in bookings), Decimal('0.00'))
    total_pending = total_agreement - total_paid
    transactions = (
        haji.transactions.select_related('booking', 'receipt')
        .order_by('transaction_date', 'sr_no')
    )
    return render(
        request,
        'hajis/haji_print.html',
        {
            'haji': haji,
            'bookings': bookings,
            'primary_booking': primary_booking,
            'assigned_agent': primary_booking.agent if (primary_booking and primary_booking.agent_id) else None,
            'total_agreement': total_agreement,
            'total_paid': total_paid,
            'total_pending': total_pending,
            'transactions': transactions,
        },
    )


@permission_check(lambda u: u.can_delete_hajis, 'Only Super Admin or Manager can delete Haji records.')
@require_POST
def haji_soft_delete_view(request, pk):
    haji = get_object_or_404(Haji, pk=pk)
    haji.soft_delete(user=request.user)
    log_audit_event(
        action='SOFT_DELETE',
        model_name='Haji',
        object_id=haji.pk,
        object_repr=str(haji),
        notes='Haji soft-deleted with financial history preserved.',
        request=request,
    )
    messages.success(request, f'Haji {haji.display_name} ({haji.formatted_serial}) has been archived.')
    return redirect('hajis:list')


@permission_check(lambda u: u.can_verify_welcome_kit, 'You are not authorized to send Welcome Kit OTPs.')
@require_POST
def welcome_kit_send_otp_view(request, pk):
    """Send real SMS OTP exclusively to the Haji's registered database mobile number."""
    haji = get_object_or_404(Haji, pk=pk)
    is_resend = str(request.POST.get('resend', '')).strip().lower() in ('1', 'true', 'yes')
    try:
        payload = request_welcome_kit_otp(
            haji,
            request.user,
            ip_address=get_client_ip(request),
            is_resend=is_resend,
            request=request,
        )
        return JsonResponse(payload)
    except ValidationError as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        return JsonResponse({'ok': False, 'error': msg}, status=400)


@permission_check(lambda u: u.can_verify_welcome_kit, 'You are not authorized to verify Welcome Kit OTPs.')
@require_POST
def welcome_kit_verify_otp_view(request, pk):
    """Verify 6-digit OTP server-side and complete Welcome Kit handover atomically."""
    haji = get_object_or_404(Haji, pk=pk)
    otp_code = ''
    remarks = ''
    if request.content_type and 'application/json' in request.content_type:
        try:
            body = json.loads(request.body.decode('utf-8') or '{}')
        except ValueError:
            body = {}
        otp_code = str(body.get('otp', '') or '')
        remarks = str(body.get('remarks', '') or '')
    else:
        otp_code = request.POST.get('otp', '')
        remarks = request.POST.get('remarks', '')

    try:
        payload = verify_welcome_kit_otp(
            haji,
            otp_code,
            request.user,
            remarks=remarks,
            ip_address=get_client_ip(request),
            request=request,
        )
        return JsonResponse(payload)
    except ValidationError as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        handover = WelcomeKitHandover.objects.filter(haji=haji).first()
        return JsonResponse(
            {
                'ok': False,
                'error': msg,
                'handover_status': handover.handover_status if handover else '',
                'handover_status_label': handover.get_handover_status_display() if handover else '',
            },
            status=400,
        )


@permission_check(
    lambda u: u.can_authorize_welcome_kit_exception,
    'Only Company Admin can authorize an offline Welcome Kit handover exception.',
)
@require_POST
def welcome_kit_exception_view(request, pk):
    """Separate Admin-only offline handover exception workflow with mandatory reason."""
    haji = get_object_or_404(Haji, pk=pk)
    reason = request.POST.get('exception_reason', '')
    remarks = request.POST.get('remarks', '')
    try:
        authorize_offline_kit_exception(
            haji,
            request.user,
            reason=reason,
            remarks=remarks,
            ip_address=get_client_ip(request),
            request=request,
        )
        messages.success(request, 'Admin offline Welcome Kit exception recorded & audited.')
    except ValidationError as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        messages.error(request, msg)
    return redirect('hajis:detail', pk=haji.pk)


@permission_check(lambda u: u.can_view_welcome_kit_reports, 'You are not authorized to view Welcome Kit handover reports.')
def welcome_kit_reports_view(request):
    """Welcome Kit dashboard statistics, filterable handover audit history, and Excel/PDF exports."""
    q = (request.GET.get('q') or '').strip()
    reg_no = (request.GET.get('reg_no') or '').strip()
    staff_id = (request.GET.get('staff') or '').strip()
    status_filter = (request.GET.get('status') or '').strip()
    date_from = (request.GET.get('date_from') or '').strip()
    date_to = (request.GET.get('date_to') or '').strip()

    # Dashboard Statistics across current tenant
    active_handovers = WelcomeKitHandover.objects.filter(haji__is_deleted=False)
    wk_stats = {
        'pending': Haji.objects.filter(welcome_kit_received=False).count(),
        'otp_requested': active_handovers.filter(handover_status=WelcomeKitHandover.STATUS_OTP_REQUESTED).count(),
        'otp_sent': WelcomeKitOTPAttempt.objects.filter(
            haji__is_deleted=False,
            status=WelcomeKitOTPAttempt.STATUS_SENT,
        ).count(),
        'verification_pending': active_handovers.filter(
            handover_status=WelcomeKitHandover.STATUS_VERIFICATION_PENDING
        ).count(),
        'delivered': Haji.objects.filter(welcome_kit_received=True).count(),
        'expired': active_handovers.filter(handover_status=WelcomeKitHandover.STATUS_EXPIRED).count(),
        'failed': active_handovers.filter(handover_status=WelcomeKitHandover.STATUS_FAILED).count(),
    }

    logs_qs = WelcomeKitAuditLog.objects.select_related('haji', 'actor', 'otp_attempt', 'handover').filter(
        haji__is_deleted=False
    )
    if q:
        logs_qs = logs_qs.filter(Q(haji__full_name__icontains=q) | Q(haji__surname__icontains=q))
    if reg_no:
        digits = ''.join(ch for ch in reg_no if ch.isdigit())
        if digits:
            logs_qs = logs_qs.filter(haji__serial_number=int(digits))
        else:
            logs_qs = logs_qs.filter(Q(haji__full_name__icontains=reg_no))
    if staff_id and staff_id.isdigit():
        logs_qs = logs_qs.filter(actor_id=int(staff_id))
    if status_filter:
        logs_qs = logs_qs.filter(handover_status=status_filter)
    if date_from:
        logs_qs = logs_qs.filter(created_at__date__gte=date_from)
    if date_to:
        logs_qs = logs_qs.filter(created_at__date__lte=date_to)

    export_fmt = (request.GET.get('export') or '').strip().lower()
    if export_fmt in ('excel', 'pdf'):
        headers = [
            'Date & Time',
            'Reg No',
            'Haji Name',
            'Mobile Number',
            'Staff Member',
            'OTP Status',
            'Handover Status',
            'Event / Details',
        ]
        rows = [
            [
                timezone.localtime(item.created_at).strftime('%d-%m-%Y %I:%M %p'),
                item.haji.formatted_serial,
                item.haji.display_name,
                item.masked_mobile or mask_mobile_number(item.haji.contact_number),
                item.actor.display_name if item.actor else '—',
                item.otp_status or '—',
                item.handover_status or '—',
                (item.details or item.get_event_type_display())[:120],
            ]
            for item in logs_qs[:1000]
        ]
        summary = ['SUMMARY', f'Delivered: {wk_stats["delivered"]}', f'Pending: {wk_stats["pending"]}', '', '', '', '', f'Total Events: {len(rows)}']
        if export_fmt == 'excel':
            return build_excel_response(
                'welcome_kit_handovers',
                'Welcome Kit Handover Report',
                headers,
                rows,
                summary_row=summary,
                request=request,
            )
        widths = [32 * mm, 20 * mm, 34 * mm, 28 * mm, 28 * mm, 24 * mm, 30 * mm, 55 * mm]
        return build_pdf_response(
            'welcome_kit_handovers',
            'Welcome Kit Handover Verification Report',
            headers,
            rows,
            summary_row=summary,
            col_widths=widths,
            request=request,
        )

    staff_users = CustomUser.objects.filter(is_active=True).order_by('first_name', 'username')
    return render(
        request,
        'hajis/welcome_kit_reports.html',
        {
            'active_nav': 'welcome_kit_reports',
            'wk_stats': wk_stats,
            'logs': logs_qs[:200],
            'staff_users': staff_users,
            'status_choices': WelcomeKitHandover.HANDOVER_STATUS_CHOICES,
            'filters': {
                'q': q,
                'reg_no': reg_no,
                'staff': staff_id,
                'status': status_filter,
                'date_from': date_from,
                'date_to': date_to,
            },
        },
    )
