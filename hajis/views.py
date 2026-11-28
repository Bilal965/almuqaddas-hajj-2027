"""Views for Dashboard, Haji list, registration, editing, profile, printing, exports, and soft delete."""
import io
import json
import os
from datetime import timedelta
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, DecimalField, F, Prefetch, Q, Sum, Value, When
from django.db.models.functions import Coalesce, TruncMonth
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from accounts.models import CompanySettings
from accounts.permissions import permission_check
from audit.utils import compute_model_diff, log_audit_event
from bookings.models import Booking
from documents.forms import HajiDocumentUploadForm
from documents.models import HajiDocument
from hajis.forms import HajiRegistrationForm, HajiTravelUpdateForm
from hajis.models import Haji
from hajis.templatetags.crm_filters import format_indian_currency
from packages.models import Package
from payments.models import PaymentTransaction
from reports.exports import build_excel_response, build_pdf_response


def _build_filtered_haji_queryset(request):
    """Apply search and filter parameters consistently across dashboard, lists, exports, and AJAX search."""
    q = request.GET.get('q', '').strip()
    package_id = request.GET.get('package', '').strip()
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
            queryset=Booking.objects.filter(is_active=True).select_related('package').order_by('-booking_date', '-id'),
        )
    )

    if q:
        q_filter = (
            Q(full_name__icontains=q)
            | Q(surname__icontains=q)
            | Q(contact_number__icontains=q)
            | Q(departure_place__icontains=q)
            | Q(arrival_place__icontains=q)
        )
        if request.user.can_view_sensitive_identity:
            q_filter |= Q(passport_number__icontains=q)
        if q.isdigit():
            q_filter |= Q(serial_number=int(q))
        qs = qs.filter(q_filter)

    if package_id:
        qs = qs.filter(bookings__is_active=True, bookings__package_id=package_id)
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
    }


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
            'packages': Package.objects.order_by('name'),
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
    doc = HajiDocument.objects.create(
        haji=haji,
        document_type=doc_type,
        title=title,
        file=file_obj,
        original_filename=os.path.basename(file_obj.name),
        mime_type=mime_type or 'application/octet-stream',
        file_size=file_obj.size,
        uploaded_by=user,
    )
    return doc


@permission_check(lambda u: u.can_manage_hajis, 'You do not have permission to register new Hajis.')
def haji_create_view(request):
    form = HajiRegistrationForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        with transaction.atomic():
            haji = Haji.objects.create(
                photo=cd.get('photo'),
                full_name=cd['full_name'].strip(),
                surname=cd['surname'].strip(),
                date_of_birth=cd.get('date_of_birth'),
                place_of_birth=(cd.get('place_of_birth') or '').strip(),
                contact_number=cd['contact_number'].strip(),
                emergency_contact_number=cd.get('emergency_contact_number', '').strip(),
                full_address=cd['full_address'].strip(),
                passport_number=cd.get('passport_number', ''),
                passport_issue_date=cd.get('passport_issue_date'),
                passport_issue_place=(cd.get('passport_issue_place') or '').strip(),
                passport_expiry_date=cd.get('passport_expiry_date'),
                pan_number=cd.get('pan_number', ''),
                aadhaar_number=cd.get('aadhaar_number', ''),
                departure_place=(cd.get('departure_place') or '').strip(),
                arrival_place=(cd.get('arrival_place') or '').strip(),
                tentative_departure_date=cd.get('tentative_departure_date'),
                tentative_arrival_date=cd.get('tentative_arrival_date'),
                created_by=request.user,
                updated_by=request.user,
            )

            pkg = cd['package']
            booking = Booking.objects.create(
                haji=haji,
                package=pkg,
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

            # Save uploaded supporting documents in private vault
            doc_map = [
                ('passport_document', HajiDocument.TYPE_PASSPORT),
                ('aadhaar_document', HajiDocument.TYPE_AADHAAR),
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

        log_audit_event(
            action='CREATE',
            model_name='Haji',
            object_id=haji.pk,
            object_repr=str(haji),
            notes=f'Package: {pkg.name}, Agreement: {booking.agreement_amount}',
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
    return render(
        request,
        'hajis/haji_form.html',
        {
            'form': form,
            'page_title': 'Register New Haji',
            'is_edit': False,
            'packages_rates_json': json.dumps(packages_json),
            'active_nav': 'add_haji',
        },
    )


@permission_check(lambda u: u.can_manage_hajis, 'You do not have permission to edit Haji profiles.')
def haji_edit_view(request, pk):
    haji = get_object_or_404(Haji, pk=pk)
    primary_booking = haji.primary_booking
    old_haji_data = {
        'full_name': haji.full_name,
        'surname': haji.surname,
        'date_of_birth': haji.date_of_birth,
        'place_of_birth': haji.place_of_birth,
        'contact_number': haji.contact_number,
        'emergency_contact_number': haji.emergency_contact_number,
        'full_address': haji.full_address,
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
    }

    form = HajiRegistrationForm(
        request.POST or None,
        request.FILES or None,
        haji_instance=haji,
        booking_instance=primary_booking,
    )
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        with transaction.atomic():
            if cd.get('photo'):
                haji.photo = cd['photo']
            haji.full_name = cd['full_name'].strip()
            haji.surname = cd['surname'].strip()
            haji.date_of_birth = cd.get('date_of_birth')
            haji.place_of_birth = (cd.get('place_of_birth') or '').strip()
            haji.contact_number = cd['contact_number'].strip()
            haji.emergency_contact_number = cd.get('emergency_contact_number', '').strip()
            haji.full_address = cd['full_address'].strip()
            haji.passport_number = cd.get('passport_number', '')
            haji.passport_issue_date = cd.get('passport_issue_date')
            haji.passport_issue_place = (cd.get('passport_issue_place') or '').strip()
            haji.passport_expiry_date = cd.get('passport_expiry_date')
            haji.pan_number = cd.get('pan_number', '')
            haji.aadhaar_number = cd.get('aadhaar_number', '')
            haji.departure_place = (cd.get('departure_place') or '').strip()
            haji.arrival_place = (cd.get('arrival_place') or '').strip()
            haji.tentative_departure_date = cd.get('tentative_departure_date')
            haji.tentative_arrival_date = cd.get('tentative_arrival_date')
            haji.updated_by = request.user
            haji.save()

            if primary_booking and cd.get('package'):
                locked_booking = Booking.objects.select_for_update().get(pk=primary_booking.pk)
                locked_booking.package = cd['package']
                locked_booking.package_name_snapshot = cd['package'].name
                locked_booking.package_rate_snapshot = cd['package_rate']
                locked_booking.agreement_amount = cd['agreement_amount']
                locked_booking.room_sharing = cd['room_sharing']
                locked_booking.booking_date = cd['booking_date']
                locked_booking.booking_remarks = cd.get('booking_remarks', '').strip()
                locked_booking.updated_by = request.user
                locked_booking.save()
                locked_booking.recalculate_financials()
            elif not primary_booking and cd.get('package'):
                new_booking = Booking.objects.create(
                    haji=haji,
                    package=cd['package'],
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
                ('aadhaar_document', HajiDocument.TYPE_AADHAAR),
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

        changes = compute_model_diff(
            haji,
            old_haji_data,
            list(old_haji_data.keys()),
        )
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
    return render(
        request,
        'hajis/haji_form.html',
        {
            'form': form,
            'haji': haji,
            'booking': primary_booking,
            'page_title': f'Edit Haji: {haji.display_name}',
            'is_edit': True,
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
                queryset=Booking.objects.filter(is_active=True).select_related('package').order_by('-booking_date', '-id'),
            ),
            Prefetch(
                'documents',
                queryset=HajiDocument.objects.select_related('uploaded_by').order_by('-uploaded_at'),
            ),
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
        doc_form.fields['document_type'].choices = [
            (HajiDocument.TYPE_PAYMENT_RECEIPT, 'Payment Receipt')
        ]

    travel_form = HajiTravelUpdateForm(instance=haji)

    return render(
        request,
        'hajis/haji_detail.html',
        {
            'haji': haji,
            'bookings': bookings,
            'primary_booking': primary_booking,
            'total_agreement': total_agreement,
            'total_paid': total_paid,
            'total_pending': total_pending,
            'transactions': transactions,
            'documents': visible_docs,
            'doc_form': doc_form,
            'travel_form': travel_form,
            'active_nav': 'hajis',
        },
    )


@permission_check(lambda u: u.can_manage_hajis, 'You do not have permission to update travel details.')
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
        'Passport No',
        'Issue Date',
        'Issue Place',
        'Expiry Date',
        'Departure Place',
        'Arrival Place',
        'Tentative Departure',
        'Tentative Arrival',
        'Package',
        'Agreement (Rs.)',
        'Paid (Rs.)',
        'Pending (Rs.)',
        'Status',
    ]
    rows = []
    for h in qs:
        b = h.primary_booking
        rows.append([
            h.formatted_serial,
            h.full_name,
            h.surname,
            h.date_of_birth.strftime('%d-%m-%Y') if (can_sensitive and h.date_of_birth) else ('Restricted' if not can_sensitive else '—'),
            h.place_of_birth if can_sensitive else 'Restricted',
            h.contact_number,
            (h.passport_number or '—') if can_sensitive else h.masked_passport,
            h.passport_issue_date.strftime('%d-%m-%Y') if (can_sensitive and h.passport_issue_date) else ('Restricted' if not can_sensitive else '—'),
            (h.passport_issue_place or '—') if can_sensitive else 'Restricted',
            h.passport_expiry_date.strftime('%d-%m-%Y') if (can_sensitive and h.passport_expiry_date) else ('Restricted' if not can_sensitive else '—'),
            h.departure_place or '—',
            h.arrival_place or '—',
            h.tentative_departure_date.strftime('%d-%m-%Y') if h.tentative_departure_date else '—',
            h.tentative_arrival_date.strftime('%d-%m-%Y') if h.tentative_arrival_date else '—',
            b.package_name_snapshot if b else '—',
            b.agreement_amount if b else Decimal('0.00'),
            b.total_paid if b else Decimal('0.00'),
            b.pending_amount if b else Decimal('0.00'),
            b.get_payment_status_display() if b else 'No Booking',
        ])
    return headers, rows


@login_required
def haji_export_excel_view(request):
    headers, rows = _build_haji_directory_export_data(request)
    return build_excel_response(
        'almuqaddas_haji_directory',
        'Haji Directory',
        headers,
        rows,
        request=request,
    )


@login_required
def haji_export_pdf_view(request):
    headers, rows = _build_haji_directory_export_data(request)
    # Compact PDF column subset that fits cleanly on landscape A4
    compact_indices = [0, 1, 2, 5, 6, 9, 10, 11, 12, 14, 15, 17, 18]
    pdf_headers = [headers[i] for i in compact_indices]
    pdf_rows = [[r[i] for i in compact_indices] for r in rows]
    return build_pdf_response(
        'almuqaddas_haji_directory',
        'Haji Directory (Personal, Passport & Travel)',
        pdf_headers,
        pdf_rows,
        request=request,
    )


@login_required
def haji_profile_pdf_view(request, pk):
    """Generate a single Haji complete profile PDF including personal, passport, travel, and payments."""
    haji = get_object_or_404(
        Haji.objects.prefetch_related(
            Prefetch(
                'bookings',
                queryset=Booking.objects.filter(is_active=True).select_related('package').order_by('-booking_date', '-id'),
            )
        ),
        pk=pk,
    )
    can_sensitive = request.user.can_view_sensitive_identity
    company = CompanySettings.get_solo()
    bookings = list(haji.bookings.all())
    transactions = haji.transactions.select_related('booking').order_by('transaction_date', 'sr_no')

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16*mm, rightMargin=16*mm, topMargin=14*mm, bottomMargin=14*mm)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('HTitle', parent=styles['Heading1'], fontSize=15, textColor=colors.HexColor('#0F3D7A'), spaceAfter=2)
    sec_style = ParagraphStyle('SecHdr', parent=styles['Heading3'], fontSize=10.5, textColor=colors.HexColor('#0F3D7A'), spaceBefore=8, spaceAfter=4)
    sub_style = ParagraphStyle('HSub', parent=styles['Normal'], fontSize=8.5, textColor=colors.HexColor('#475569'), spaceAfter=6)

    elements = [
        Paragraph(company.company_name, title_style),
        Paragraph(f'{company.tagline} | Haji Profile Export ({haji.formatted_serial})', sub_style),
        Paragraph('1. Personal Information', sec_style),
    ]

    p_rows = [
        ['Serial No.', haji.formatted_serial, 'Full Name', haji.display_name],
        ['Date of Birth', haji.date_of_birth.strftime('%d-%b-%Y') if (can_sensitive and haji.date_of_birth) else ('Restricted' if not can_sensitive else '-'), 'Place of Birth', (haji.place_of_birth or '-') if can_sensitive else 'Restricted'],
        ['Contact No.', haji.contact_number, 'Emergency Contact', haji.emergency_contact_number or '-'],
        ['Address', haji.full_address if can_sensitive else 'Restricted', '', ''],
    ]
    t1 = Table(p_rows, colWidths=[34*mm, 54*mm, 34*mm, 54*mm])
    t1.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F1F5F9')),
        ('BACKGROUND', (2, 0), (2, -1), colors.HexColor('#F1F5F9')),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('SPAN', (1, 3), (3, 3)),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    elements.append(t1)

    elements.append(Paragraph('2. Passport Information', sec_style))
    pp_status = haji.passport_status_info['label'] if can_sensitive else 'Restricted'
    pp_rows = [
        ['Passport No.', (haji.passport_number or '-') if can_sensitive else haji.masked_passport, 'Status', pp_status],
        ['Date of Issue', haji.passport_issue_date.strftime('%d-%b-%Y') if (can_sensitive and haji.passport_issue_date) else ('Restricted' if not can_sensitive else '-'), 'Place of Issue', (haji.passport_issue_place or '-') if can_sensitive else 'Restricted'],
        ['Date of Expiry', haji.passport_expiry_date.strftime('%d-%b-%Y') if (can_sensitive and haji.passport_expiry_date) else ('Restricted' if not can_sensitive else '-'), 'PAN / Aadhaar', f'{haji.pan_number or "-"} / {haji.aadhaar_number or "-"}' if can_sensitive else f'{haji.masked_pan} / {haji.masked_aadhaar}'],
    ]
    t2 = Table(pp_rows, colWidths=[34*mm, 54*mm, 34*mm, 54*mm])
    t2.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F1F5F9')),
        ('BACKGROUND', (2, 0), (2, -1), colors.HexColor('#F1F5F9')),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    elements.append(t2)

    elements.append(Paragraph('3. Travel & Departure Information (Tentative)', sec_style))
    tr_rows = [
        ['Place of Departure', haji.departure_place or '-', 'Place of Arrival', haji.arrival_place or '-'],
        ['Tentative Departure', haji.tentative_departure_date.strftime('%d-%b-%Y') if haji.tentative_departure_date else '-', 'Tentative Arrival', haji.tentative_arrival_date.strftime('%d-%b-%Y') if haji.tentative_arrival_date else '-'],
    ]
    t3 = Table(tr_rows, colWidths=[34*mm, 54*mm, 34*mm, 54*mm])
    t3.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F1F5F9')),
        ('BACKGROUND', (2, 0), (2, -1), colors.HexColor('#F1F5F9')),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    elements.append(t3)

    if bookings:
        elements.append(Paragraph('4. Package & Financial Summary', sec_style))
        b_rows = [['Package', 'Sharing', 'Agreement', 'Paid', 'Pending', 'Status']]
        for b in bookings:
            b_rows.append([
                b.package_name_snapshot,
                b.room_sharing,
                format_indian_currency(b.agreement_amount).replace('₹', 'Rs. '),
                format_indian_currency(b.total_paid).replace('₹', 'Rs. '),
                format_indian_currency(b.pending_amount).replace('₹', 'Rs. '),
                b.get_payment_status_display(),
            ])
        t4 = Table(b_rows, colWidths=[46*mm, 30*mm, 26*mm, 26*mm, 26*mm, 22*mm])
        t4.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F3D7A')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(t4)

    if transactions:
        elements.append(Paragraph('5. Payment History', sec_style))
        tx_rows = [['SR NO', 'Date', 'Mode', 'Reference', 'Amount', 'Status']]
        for tx in transactions:
            tx_rows.append([
                f'#{tx.sr_no}',
                tx.transaction_date.strftime('%d-%b-%Y'),
                tx.payment_mode,
                tx.reference_no or '-',
                format_indian_currency(tx.amount).replace('₹', 'Rs. '),
                tx.get_status_display(),
            ])
        t5 = Table(tx_rows, colWidths=[18*mm, 28*mm, 30*mm, 44*mm, 30*mm, 26*mm])
        t5.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F3D7A')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(t5)

    doc.build(elements)
    buf.seek(0)
    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{haji.formatted_serial}_profile.pdf"'
    return resp


@login_required
def haji_print_view(request, pk):
    haji = get_object_or_404(
        Haji.objects.prefetch_related(
            Prefetch(
                'bookings',
                queryset=Booking.objects.filter(is_active=True).select_related('package').order_by('-booking_date', '-id'),
            )
        ),
        pk=pk,
    )
    bookings = list(haji.bookings.all())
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
            'primary_booking': bookings[0] if bookings else None,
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
