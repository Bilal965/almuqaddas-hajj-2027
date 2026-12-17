"""Dashboard, Haji CRUD, Visa/Ticket/Insurance, Agent, and Package REST endpoints."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from agents.models import Agent
from audit.models import AuditLog
from audit.utils import log_audit_event
from bookings.models import Booking
from hajis.models import Haji, HajiFlightTicket, HajiTravelInsurance, HajiVisa
from hajis.validators import (
    DUPLICATE_AADHAAR_MSG,
    DUPLICATE_CONTACT_MSG,
    DUPLICATE_PAN_MSG,
    DUPLICATE_PASSPORT_MSG,
    compute_sensitive_hash,
    get_passport_frontend_rules,
    normalize_aadhaar,
    normalize_pan,
    normalize_passport,
    normalize_phone_number,
)
from hajis.views import _build_filtered_haji_queryset, _compute_dashboard_metrics
from packages.models import Package
from payments.models import PaymentTransaction
from .models import MobileNotification
from .notifications_service import dispatch_role_notification
from .pagination import StandardResultsSetPagination
from .permissions import (
    CanManageAgents,
    CanManageHajis,
    CanManageOperations,
    CanManagePackages,
)
from .serializers import (
    serialize_agent,
    serialize_haji_detail,
    serialize_haji_summary,
    serialize_insurance,
    serialize_package,
    serialize_payment,
    serialize_ticket,
    serialize_visa,
)


def _parse_optional_date(val):
    if val in (None, ''):
        return None
    if hasattr(val, 'year'):
        return val
    parsed = parse_date(str(val).strip())
    if parsed is None:
        raise ValidationError(f'Invalid date format "{val}". Use YYYY-MM-DD.')
    return parsed


def _parse_bool(val, default=False):
    if isinstance(val, bool):
        return val
    if val in (None, ''):
        return default
    return str(val).strip().lower() in ('1', 'true', 'yes', 'on')


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_api(request):
    """Real-time CRM dashboard aggregated according to logged-in user's permissions."""
    metrics = _compute_dashboard_metrics()
    today = timezone.localdate()
    in_30_days = today + timedelta(days=30)

    upcoming_departures = list(
        Haji.objects.filter(
            tentative_departure_date__gte=today,
            tentative_departure_date__lte=in_30_days,
        )
        .order_by('tentative_departure_date')[:6]
    )
    recent_hajis = list(Haji.objects.order_by('-created_at')[:6])

    today_collection = Decimal('0.00')
    if request.user.can_view_reports or request.user.can_manage_payments:
        from django.db.models import Sum
        from django.db.models.functions import Coalesce

        today_collection = (
            PaymentTransaction.objects.filter(
                status=PaymentTransaction.STATUS_SUCCESS,
                haji__is_deleted=False,
                transaction_date=today,
            ).aggregate(t=Coalesce(Sum('amount'), Decimal('0.00')))['t']
            or Decimal('0.00')
        )

    recent_payments = []
    if request.user.can_manage_payments or request.user.can_view_reports:
        txns = (
            PaymentTransaction.objects.filter(haji__is_deleted=False)
            .select_related('haji', 'booking', 'created_by', 'receipt')
            .order_by('-created_at')[:5]
        )
        recent_payments = [serialize_payment(t) for t in txns]

    recent_audit = []
    if request.user.can_view_audit_logs:
        logs = AuditLog.objects.order_by('-timestamp')[:8]
        recent_audit = [
            {
                'id': l.pk,
                'action': l.action,
                'model_name': l.model_name,
                'object_repr': l.object_repr,
                'username': l.username_snapshot,
                'notes': l.notes,
                'timestamp': l.timestamp.isoformat(),
            }
            for l in logs
        ]

    unread_notifications = MobileNotification.objects.filter(
        recipient=request.user, is_read=False
    ).count()

    alerts = metrics.get('alerts') or {}
    return Response(
        {
            'summary': {
                'total_hajis': metrics['total_registered_hajis'],
                'total_bookings': metrics['total_packages_booked'],
                'total_booking_amount': str(metrics['total_booking_amount'])
                if (request.user.can_view_reports or request.user.can_manage_payments)
                else None,
                'total_received': str(metrics['total_received'])
                if (request.user.can_view_reports or request.user.can_manage_payments)
                else None,
                'total_pending': str(metrics['total_pending'])
                if (request.user.can_view_reports or request.user.can_manage_payments)
                else None,
                'today_collection': str(today_collection)
                if (request.user.can_view_reports or request.user.can_manage_payments)
                else None,
                'fully_paid_count': metrics['fully_paid_count'],
                'partially_paid_count': metrics['partially_paid_count'],
                'unpaid_count': metrics['unpaid_count'],
            },
            'welcome_kit': metrics.get('wk_stats') or {},
            'agreements': metrics.get('agreement_stats') or {},
            'alerts': {
                'passport_expiring': alerts.get('passport_expiring', 0),
                'visa_expiring': alerts.get('visa_expiring', 0),
                'insurance_expiring': alerts.get('insurance_expiring', 0),
                'upcoming_departures': len(upcoming_departures),
            },
            'upcoming_departures': [serialize_haji_summary(h, request.user, request=request) for h in upcoming_departures],
            'recent_hajis': [serialize_haji_summary(h, request.user, request=request) for h in recent_hajis],
            'recent_payments': recent_payments,
            'recent_activities': recent_audit,
            'unread_notifications': unread_notifications,
            'passport_rules': get_passport_frontend_rules(),
        }
    )


def _apply_haji_fields(haji: Haji, data: dict, user, *, is_create: bool) -> None:
    """Validate and apply Haji fields consistently with Django unique & format rules."""
    country = (data.get('country') if 'country' in data else haji.country) or 'India'

    text_fields = (
        'full_name',
        'given_name',
        'surname',
        'place_of_birth',
        'gender',
        'nationality',
        'father_name',
        'parent_spouse_name',
        'mother_name',
        'emergency_contact_number',
        'email',
        'house_number',
        'floor_number',
        'street_building',
        'area_locality',
        'city',
        'district',
        'state',
        'pin_code',
        'country',
        'full_address',
        'passport_holder_name',
        'passport_type',
        'passport_issuing_authority',
        'passport_issue_place',
        'pan_holder_name',
        'pan_father_name',
        'pan_verification_status',
        'aadhaar_holder_name',
        'aadhaar_year_of_birth',
        'aadhaar_gender',
        'aadhaar_address',
        'aadhaar_verification_status',
        'aadhaar_linked_status',
        'pan_linked_status',
        'vaccination_remarks',
        'welcome_kit_remarks',
        'departure_place',
        'arrival_place',
    )
    for field in text_fields:
        if field in data:
            setattr(haji, field, str(data.get(field) or '').strip())

    for df in (
        'date_of_birth',
        'passport_issue_date',
        'passport_expiry_date',
        'pan_dob',
        'aadhaar_dob',
        'vaccination_date',
        'tentative_departure_date',
        'tentative_arrival_date',
    ):
        if df in data:
            setattr(haji, df, _parse_optional_date(data.get(df)))

    if 'is_vaccinated' in data:
        haji.is_vaccinated = _parse_bool(data.get('is_vaccinated'))

    if 'contact_number' in data or is_create:
        raw_contact = str(data.get('contact_number') or haji.contact_number or '').strip()
        if not raw_contact:
            raise ValidationError({'contact_number': 'Contact number is required.'})
        norm_c = normalize_phone_number(raw_contact, default_country=country)
        dup_c = Haji.objects.filter(normalized_contact=norm_c)
        if haji.pk:
            dup_c = dup_c.exclude(pk=haji.pk)
        if dup_c.exists():
            raise ValidationError({'contact_number': DUPLICATE_CONTACT_MSG})
        haji.contact_number = raw_contact
        haji.normalized_contact = norm_c

    if 'passport_number' in data:
        raw_pp = str(data.get('passport_number') or '').strip()
        if raw_pp:
            norm_pp = normalize_passport(raw_pp, country=country)
            pp_hash = compute_sensitive_hash(norm_pp)
            dup_pp = Haji.objects.filter(passport_hash=pp_hash)
            if haji.pk:
                dup_pp = dup_pp.exclude(pk=haji.pk)
            if dup_pp.exists():
                raise ValidationError({'passport_number': DUPLICATE_PASSPORT_MSG})
            haji.passport_number = norm_pp
            haji.passport_hash = pp_hash
        else:
            haji.passport_number = ''
            haji.passport_hash = ''

    # PAN & Aadhaar are strictly optional; validate & enforce uniqueness only when supplied
    if 'pan_number' in data:
        raw_pan = str(data.get('pan_number') or '').strip()
        if raw_pan:
            norm_pan = normalize_pan(raw_pan)
            pan_h = compute_sensitive_hash(norm_pan)
            dup_pan = Haji.objects.filter(pan_hash=pan_h)
            if haji.pk:
                dup_pan = dup_pan.exclude(pk=haji.pk)
            if dup_pan.exists():
                raise ValidationError({'pan_number': DUPLICATE_PAN_MSG})
            haji.pan_number = norm_pan
            haji.pan_hash = pan_h
        else:
            haji.pan_number = ''
            haji.pan_hash = ''

    if 'aadhaar_number' in data:
        raw_aad = str(data.get('aadhaar_number') or '').strip()
        if raw_aad:
            norm_aad = normalize_aadhaar(raw_aad)
            aad_h = compute_sensitive_hash(norm_aad)
            dup_aad = Haji.objects.filter(aadhaar_hash=aad_h)
            if haji.pk:
                dup_aad = dup_aad.exclude(pk=haji.pk)
            if dup_aad.exists():
                raise ValidationError({'aadhaar_number': DUPLICATE_AADHAAR_MSG})
            haji.set_aadhaar(norm_aad)
        else:
            haji.set_aadhaar('')

    if not haji.full_name:
        raise ValidationError({'full_name': 'Full name is required.'})
    if not haji.surname:
        raise ValidationError({'surname': 'Surname is required.'})

    if is_create:
        haji.created_by = user
    haji.updated_by = user


@api_view(['GET', 'POST'])
@permission_classes([CanManageHajis])
def haji_list_create_api(request):
    """List paginated Hajis with filters OR register a new Haji (with optional booking & agent)."""
    if request.method == 'GET':
        qs = _build_filtered_haji_queryset(request)
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response(
            [serialize_haji_summary(h, request.user, request=request) for h in page]
        )

    data = request.data
    try:
        with transaction.atomic():
            haji = Haji()
            _apply_haji_fields(haji, data, request.user, is_create=True)
            haji.full_clean(exclude=['serial_number'])
            haji.save()

            package_id = data.get('package_id')
            agent_id = data.get('agent_id')
            agreement_raw = data.get('agreement_amount')

            if package_id:
                pkg = get_object_or_404(Package, pk=package_id)
                try:
                    agr_amt = (
                        Decimal(str(agreement_raw)).quantize(Decimal('0.01'))
                        if agreement_raw not in (None, '')
                        else pkg.standard_rate
                    )
                except (InvalidOperation, ValueError):
                    raise ValidationError({'agreement_amount': 'Invalid agreement amount.'})
                if agr_amt < Decimal('0.00'):
                    raise ValidationError({'agreement_amount': 'Agreement amount cannot be negative.'})

                agent_obj = None
                if agent_id:
                    agent_obj = get_object_or_404(Agent, pk=agent_id)
                    if not agent_obj.is_active and not request.user.can_assign_inactive_agent:
                        raise ValidationError({'agent_id': 'Only Manager/Admin can assign an inactive agent.'})

                Booking.objects.create(
                    haji=haji,
                    package=pkg,
                    agent=agent_obj,
                    agent_assigned_at=timezone.now() if agent_obj else None,
                    package_name_snapshot=pkg.name,
                    package_rate_snapshot=pkg.standard_rate,
                    agreement_amount=agr_amt,
                    room_sharing=(data.get('room_sharing') or '4 Sharing (Quad)').strip(),
                    booking_date=_parse_optional_date(data.get('booking_date')) or timezone.localdate(),
                    booking_remarks=str(data.get('booking_remarks') or '').strip(),
                    created_by=request.user,
                    updated_by=request.user,
                )

            log_audit_event(
                'CREATE',
                model_name='Haji',
                object_id=haji.pk,
                object_repr=haji.display_name,
                notes='Registered via Mobile API',
                user=request.user,
                request=request,
            )

        dispatch_role_notification(
            event_type=MobileNotification.EVENT_HAJI_ASSIGNED,
            title='New Haji Registered',
            body=f'{haji.display_name} (HAJ-{haji.serial_number:04d}) has been registered.',
            deep_link=f'/hajis/{haji.pk}',
            haji_id=haji.pk,
            resource_type='haji',
            resource_id=haji.pk,
            exclude_user_id=request.user.pk,
        )
        return Response(
            serialize_haji_detail(haji, request.user, request=request, include_sensitive=True),
            status=status.HTTP_201_CREATED,
        )
    except ValidationError as exc:
        detail = exc.message_dict if hasattr(exc, 'message_dict') else {'detail': exc.messages}
        return Response(detail, status=status.HTTP_400_BAD_REQUEST)
    except IntegrityError:
        return Response(
            {'detail': 'Duplicate contact number, passport, PAN, or Aadhaar detected.'},
            status=status.HTTP_409_CONFLICT,
        )


@api_view(['GET', 'PATCH', 'PUT', 'DELETE'])
@permission_classes([CanManageHajis])
def haji_detail_api(request, pk: int):
    haji = get_object_or_404(Haji, pk=pk)

    if request.method == 'GET':
        unmask = _parse_bool(request.GET.get('unmask'))
        return Response(
            serialize_haji_detail(haji, request.user, request=request, include_sensitive=unmask)
        )

    if request.method == 'DELETE':
        haji.soft_delete(user=request.user)
        log_audit_event(
            'SOFT_DELETE',
            model_name='Haji',
            object_id=haji.pk,
            object_repr=haji.display_name,
            notes='Soft deleted via Mobile API',
            user=request.user,
            request=request,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    try:
        with transaction.atomic():
            _apply_haji_fields(haji, request.data, request.user, is_create=False)
            haji.full_clean(exclude=['serial_number'])
            haji.save()

            # Optional active booking update
            booking = haji.bookings.filter(is_active=True).first()
            if booking and any(k in request.data for k in ('package_id', 'agent_id', 'agreement_amount', 'room_sharing', 'booking_remarks')):
                if 'package_id' in request.data and request.data.get('package_id'):
                    pkg = get_object_or_404(Package, pk=request.data['package_id'])
                    booking.package = pkg
                    booking.package_name_snapshot = pkg.name
                    booking.package_rate_snapshot = pkg.standard_rate
                if 'agent_id' in request.data:
                    aid = request.data.get('agent_id')
                    if aid in (None, ''):
                        booking.agent = None
                    else:
                        ag = get_object_or_404(Agent, pk=aid)
                        if not ag.is_active and not request.user.can_assign_inactive_agent:
                            raise ValidationError({'agent_id': 'Only Manager/Admin can assign an inactive agent.'})
                        booking.agent = ag
                        booking.agent_assigned_at = timezone.now()
                if 'agreement_amount' in request.data and request.data.get('agreement_amount') not in (None, ''):
                    booking.agreement_amount = Decimal(str(request.data['agreement_amount'])).quantize(Decimal('0.01'))
                if 'room_sharing' in request.data:
                    booking.room_sharing = str(request.data.get('room_sharing') or booking.room_sharing).strip()
                if 'booking_remarks' in request.data:
                    booking.booking_remarks = str(request.data.get('booking_remarks') or '').strip()
                booking.updated_by = request.user
                booking.save()
                booking.recalculate_financials()

            log_audit_event(
                'UPDATE',
                model_name='Haji',
                object_id=haji.pk,
                object_repr=haji.display_name,
                notes='Updated via Mobile API',
                user=request.user,
                request=request,
            )
        return Response(serialize_haji_detail(haji, request.user, request=request, include_sensitive=True))
    except ValidationError as exc:
        detail = exc.message_dict if hasattr(exc, 'message_dict') else {'detail': exc.messages}
        return Response(detail, status=status.HTTP_400_BAD_REQUEST)
    except IntegrityError:
        return Response(
            {'detail': 'Duplicate contact number, passport, PAN, or Aadhaar detected.'},
            status=status.HTTP_409_CONFLICT,
        )


# ----------------------------------------------------------------------
# Visa, Flight Ticket, Travel Insurance APIs
# ----------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([CanManageOperations])
def haji_visas_api(request, haji_id: int | None = None):
    if request.method == 'GET':
        qs = HajiVisa.objects.select_related('haji').filter(haji__is_deleted=False)
        if haji_id:
            qs = qs.filter(haji_id=haji_id)
        q = (request.GET.get('q') or '').strip()
        if q:
            qs = qs.filter(
                Q(visa_number__icontains=q)
                | Q(visa_holder_name__icontains=q)
                | Q(haji__full_name__icontains=q)
            )
        return Response({'results': [serialize_visa(v) for v in qs[:100]]})

    haji = get_object_or_404(Haji, pk=haji_id or request.data.get('haji_id'))
    try:
        visa = HajiVisa.objects.create(
            haji=haji,
            visa_number=str(request.data.get('visa_number') or '').strip(),
            visa_holder_name=str(request.data.get('visa_holder_name') or haji.display_name).strip(),
            passport_number=str(request.data.get('passport_number') or haji.passport_number).strip().upper(),
            visa_type=str(request.data.get('visa_type') or '').strip(),
            visa_category=str(request.data.get('visa_category') or '').strip(),
            visa_issue_date=_parse_optional_date(request.data.get('visa_issue_date')),
            visa_expiry_date=_parse_optional_date(request.data.get('visa_expiry_date')),
            entry_type=str(request.data.get('entry_type') or '').strip(),
            duration_of_stay=str(request.data.get('duration_of_stay') or '').strip(),
            issuing_authority=str(request.data.get('issuing_authority') or '').strip(),
            visa_status=str(request.data.get('visa_status') or '').strip(),
            remarks=str(request.data.get('remarks') or '').strip(),
            verification_status=str(request.data.get('verification_status') or HajiVisa.REVIEW_CONFIRMED),
            confirmed_by=request.user,
            confirmed_at=timezone.now(),
        )
        return Response(serialize_visa(visa), status=status.HTTP_201_CREATED)
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['PATCH', 'DELETE'])
@permission_classes([CanManageOperations])
def visa_detail_api(request, pk: int):
    visa = get_object_or_404(HajiVisa, pk=pk, haji__is_deleted=False)
    if request.method == 'DELETE':
        visa.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    try:
        for f in ('visa_number', 'visa_holder_name', 'passport_number', 'visa_type', 'visa_category', 'entry_type', 'duration_of_stay', 'issuing_authority', 'visa_status', 'remarks', 'verification_status'):
            if f in request.data:
                setattr(visa, f, str(request.data.get(f) or '').strip())
        for df in ('visa_issue_date', 'visa_expiry_date'):
            if df in request.data:
                setattr(visa, df, _parse_optional_date(request.data.get(df)))
        visa.save()
        return Response(serialize_visa(visa))
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET', 'POST'])
@permission_classes([CanManageOperations])
def haji_tickets_api(request, haji_id: int | None = None):
    if request.method == 'GET':
        qs = HajiFlightTicket.objects.select_related('haji').filter(haji__is_deleted=False)
        if haji_id:
            qs = qs.filter(haji_id=haji_id)
        q = (request.GET.get('q') or '').strip()
        if q:
            qs = qs.filter(
                Q(pnr__icontains=q)
                | Q(ticket_number__icontains=q)
                | Q(flight_number__icontains=q)
                | Q(haji__full_name__icontains=q)
            )
        return Response({'results': [serialize_ticket(t) for t in qs[:100]]})

    haji = get_object_or_404(Haji, pk=haji_id or request.data.get('haji_id'))
    try:
        ticket = HajiFlightTicket.objects.create(
            haji=haji,
            passenger_name=str(request.data.get('passenger_name') or haji.display_name).strip(),
            ticket_number=str(request.data.get('ticket_number') or '').strip(),
            pnr=str(request.data.get('pnr') or '').strip().upper(),
            airline_name=str(request.data.get('airline_name') or '').strip(),
            airline_code=str(request.data.get('airline_code') or '').strip().upper(),
            flight_number=str(request.data.get('flight_number') or '').strip().upper(),
            departure_airport=str(request.data.get('departure_airport') or '').strip(),
            arrival_airport=str(request.data.get('arrival_airport') or '').strip(),
            departure_date=_parse_optional_date(request.data.get('departure_date')),
            departure_time=str(request.data.get('departure_time') or '').strip(),
            arrival_date=_parse_optional_date(request.data.get('arrival_date')),
            arrival_time=str(request.data.get('arrival_time') or '').strip(),
            return_flight_details=str(request.data.get('return_flight_details') or '').strip(),
            baggage_allowance=str(request.data.get('baggage_allowance') or '').strip(),
            seat_number=str(request.data.get('seat_number') or '').strip(),
            ticket_issue_date=_parse_optional_date(request.data.get('ticket_issue_date')),
            ticket_status=str(request.data.get('ticket_status') or '').strip(),
            verification_status=str(request.data.get('verification_status') or HajiVisa.REVIEW_CONFIRMED),
            confirmed_by=request.user,
            confirmed_at=timezone.now(),
        )
        return Response(serialize_ticket(ticket), status=status.HTTP_201_CREATED)
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['PATCH', 'DELETE'])
@permission_classes([CanManageOperations])
def ticket_detail_api(request, pk: int):
    ticket = get_object_or_404(HajiFlightTicket, pk=pk, haji__is_deleted=False)
    if request.method == 'DELETE':
        ticket.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    try:
        for f in ('passenger_name', 'ticket_number', 'pnr', 'airline_name', 'airline_code', 'flight_number', 'departure_airport', 'arrival_airport', 'departure_time', 'arrival_time', 'return_flight_details', 'baggage_allowance', 'seat_number', 'ticket_status', 'verification_status'):
            if f in request.data:
                setattr(ticket, f, str(request.data.get(f) or '').strip())
        for df in ('departure_date', 'arrival_date', 'ticket_issue_date'):
            if df in request.data:
                setattr(ticket, df, _parse_optional_date(request.data.get(df)))
        ticket.save()
        return Response(serialize_ticket(ticket))
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET', 'POST'])
@permission_classes([CanManageOperations])
def haji_insurance_api(request, haji_id: int | None = None):
    if request.method == 'GET':
        qs = HajiTravelInsurance.objects.select_related('haji').filter(haji__is_deleted=False)
        if haji_id:
            qs = qs.filter(haji_id=haji_id)
        q = (request.GET.get('q') or '').strip()
        if q:
            qs = qs.filter(
                Q(policy_number__icontains=q)
                | Q(insurance_provider__icontains=q)
                | Q(haji__full_name__icontains=q)
            )
        return Response({'results': [serialize_insurance(i) for i in qs[:100]]})

    haji = get_object_or_404(Haji, pk=haji_id or request.data.get('haji_id'))
    try:
        ins = HajiTravelInsurance.objects.create(
            haji=haji,
            insurance_provider=str(request.data.get('insurance_provider') or '').strip(),
            policy_number=str(request.data.get('policy_number') or '').strip(),
            policy_holder_name=str(request.data.get('policy_holder_name') or haji.display_name).strip(),
            passport_number=str(request.data.get('passport_number') or haji.passport_number).strip().upper(),
            policy_type=str(request.data.get('policy_type') or '').strip(),
            policy_start_date=_parse_optional_date(request.data.get('policy_start_date')),
            policy_end_date=_parse_optional_date(request.data.get('policy_end_date')),
            coverage_amount=str(request.data.get('coverage_amount') or '').strip(),
            coverage_currency=str(request.data.get('coverage_currency') or 'USD').strip(),
            emergency_assistance_number=str(request.data.get('emergency_assistance_number') or '').strip(),
            insurance_issue_date=_parse_optional_date(request.data.get('insurance_issue_date')),
            insurance_status=str(request.data.get('insurance_status') or '').strip(),
            verification_status=str(request.data.get('verification_status') or HajiVisa.REVIEW_CONFIRMED),
            confirmed_by=request.user,
            confirmed_at=timezone.now(),
        )
        return Response(serialize_insurance(ins), status=status.HTTP_201_CREATED)
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['PATCH', 'DELETE'])
@permission_classes([CanManageOperations])
def insurance_detail_api(request, pk: int):
    ins = get_object_or_404(HajiTravelInsurance, pk=pk, haji__is_deleted=False)
    if request.method == 'DELETE':
        ins.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    try:
        for f in ('insurance_provider', 'policy_number', 'policy_holder_name', 'passport_number', 'policy_type', 'coverage_amount', 'coverage_currency', 'emergency_assistance_number', 'insurance_status', 'verification_status'):
            if f in request.data:
                setattr(ins, f, str(request.data.get(f) or '').strip())
        for df in ('policy_start_date', 'policy_end_date', 'insurance_issue_date'):
            if df in request.data:
                setattr(ins, df, _parse_optional_date(request.data.get(df)))
        ins.save()
        return Response(serialize_insurance(ins))
    except ValidationError as exc:
        return Response({'detail': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)


# ----------------------------------------------------------------------
# Agents & Packages CRUD APIs
# ----------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([CanManageAgents])
def agent_list_create_api(request):
    if request.method == 'GET':
        qs = Agent.objects.annotate(bookings_count=Count('bookings', filter=Q(bookings__is_active=True, bookings__haji__is_deleted=False)))
        q = (request.GET.get('q') or '').strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(agent_id__icontains=q) | Q(contact_number__icontains=q) | Q(agency_name__icontains=q))
        active_only = request.GET.get('active')
        if active_only == '1':
            qs = qs.filter(is_active=True)
        items = []
        for a in qs:
            d = serialize_agent(a)
            d['bookings_count'] = a.bookings_count
            items.append(d)
        return Response({'results': items})

    name = str(request.data.get('name') or '').strip()
    contact = str(request.data.get('contact_number') or '').strip()
    if not name or not contact:
        return Response({'detail': 'Agent name and contact number are required.'}, status=status.HTTP_400_BAD_REQUEST)
    agent = Agent.objects.create(
        name=name,
        contact_number=contact,
        alternate_contact_number=str(request.data.get('alternate_contact_number') or '').strip(),
        email=str(request.data.get('email') or '').strip(),
        address=str(request.data.get('address') or '').strip(),
        agency_name=str(request.data.get('agency_name') or '').strip(),
        is_active=_parse_bool(request.data.get('is_active'), True),
        remarks=str(request.data.get('remarks') or '').strip(),
        created_by=request.user,
    )
    return Response(serialize_agent(agent), status=status.HTTP_201_CREATED)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([CanManageAgents])
def agent_detail_api(request, pk: int):
    agent = get_object_or_404(Agent, pk=pk)
    if request.method == 'GET':
        data = serialize_agent(agent)
        data['assigned_hajis'] = [
            serialize_haji_summary(b.haji, request.user, booking=b, request=request)
            for b in agent.bookings.filter(is_active=True, haji__is_deleted=False).select_related('haji', 'package')[:50]
        ]
        return Response(data)
    if request.method == 'DELETE':
        if agent.bookings.exists():
            agent.is_active = False
            agent.save(update_fields=['is_active', 'updated_at'])
            return Response({'detail': 'Agent deactivated (linked bookings exist).'})
        agent.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    for f in ('name', 'contact_number', 'alternate_contact_number', 'email', 'address', 'agency_name', 'remarks'):
        if f in request.data:
            setattr(agent, f, str(request.data.get(f) or '').strip())
    if 'is_active' in request.data:
        agent.is_active = _parse_bool(request.data.get('is_active'), agent.is_active)
    agent.save()
    return Response(serialize_agent(agent))


@api_view(['GET', 'POST'])
@permission_classes([CanManagePackages])
def package_list_create_api(request):
    if request.method == 'GET':
        qs = Package.objects.annotate(bookings_count=Count('bookings', filter=Q(bookings__is_active=True, bookings__haji__is_deleted=False)))
        if request.GET.get('active') == '1':
            qs = qs.filter(is_active=True)
        q = (request.GET.get('q') or '').strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(duration__icontains=q))
        items = []
        for p in qs:
            d = serialize_package(p)
            d['bookings_count'] = p.bookings_count
            items.append(d)
        return Response({'results': items})

    name = str(request.data.get('name') or '').strip()
    if not name:
        return Response({'detail': 'Package name is required.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        rate = Decimal(str(request.data.get('standard_rate') or '0')).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return Response({'detail': 'Invalid standard rate.'}, status=status.HTTP_400_BAD_REQUEST)
    pkg = Package.objects.create(
        name=name,
        category=str(request.data.get('category') or Package.CATEGORY_UMRAH),
        duration=str(request.data.get('duration') or '').strip(),
        standard_rate=rate,
        description=str(request.data.get('description') or '').strip(),
        is_active=_parse_bool(request.data.get('is_active'), True),
        created_by=request.user,
    )
    return Response(serialize_package(pkg), status=status.HTTP_201_CREATED)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([CanManagePackages])
def package_detail_api(request, pk: int):
    pkg = get_object_or_404(Package, pk=pk)
    if request.method == 'GET':
        return Response(serialize_package(pkg))
    if request.method == 'DELETE':
        if pkg.bookings.exists():
            pkg.is_active = False
            pkg.save(update_fields=['is_active', 'updated_at'])
            return Response({'detail': 'Package archived (linked bookings exist).'})
        pkg.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    for f in ('name', 'category', 'duration', 'description'):
        if f in request.data:
            setattr(pkg, f, str(request.data.get(f) or '').strip())
    if 'standard_rate' in request.data:
        pkg.standard_rate = Decimal(str(request.data['standard_rate'])).quantize(Decimal('0.01'))
    if 'is_active' in request.data:
        pkg.is_active = _parse_bool(request.data.get('is_active'), pkg.is_active)
    pkg.save()
    return Response(serialize_package(pkg))
