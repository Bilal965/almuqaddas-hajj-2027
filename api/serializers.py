"""Structured JSON serializers translating CRM models & masked identity data for mobile."""
from decimal import Decimal
from django.utils import timezone

from accounts.models import CompanySettings
from agreements.models import ModelAgreement, ModelAgreementEmailLog
from agents.models import Agent
from bookings.models import Booking
from bulk_imports.models import BulkImportBatch, BulkImportRow
from documents.models import HajiDocument
from hajis.models import Haji, HajiFlightTicket, HajiTravelInsurance, HajiVisa, WelcomeKitHandover
from bulk_imports.validator import (
    mask_aadhaar_val as mask_aadhaar_number,
    mask_pan_val as mask_pan_number,
    mask_passport_val as mask_passport_number,
)
from hajis.welcome_kit_otp import mask_mobile_number
from packages.models import Package
from payments.models import PaymentTransaction
from payments.services import amount_to_indian_words


def _abs_url(request, file_field) -> str:
    if not file_field:
        return ''
    try:
        url = file_field.url
    except Exception:
        return ''
    if request and url.startswith('/'):
        return request.build_absolute_uri(url)
    return url


def serialize_tenant_branding(tenant, request=None) -> dict:
    cs = CompanySettings.get_solo()
    return {
        'id': tenant.pk if tenant else None,
        'slug': tenant.slug if tenant else '',
        'name': cs.company_name or (tenant.name if tenant else 'Haji Management CRM'),
        'short_name': cs.short_name or cs.company_name or (tenant.name if tenant else 'SR CRM'),
        'tagline': cs.tagline or '',
        'primary_color': cs.primary_color or '#0F3D7A',
        'secondary_color': cs.secondary_color or '#1E293B',
        'default_currency': cs.default_currency or '₹',
        'default_country': cs.default_country or 'India',
        'logo_url': _abs_url(request, cs.logo),
        'login_logo_url': _abs_url(request, cs.login_logo or cs.logo),
        'support_email': cs.support_email or cs.contact_email or '',
        'contact_phone': cs.contact_phone or '',
        'office_address': cs.office_address or '',
        'website': cs.website or '',
    }


def serialize_user(user) -> dict:
    return {
        'id': user.pk,
        'username': user.username,
        'email': user.email,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'display_name': user.display_name,
        'role': user.role,
        'role_display': user.get_role_display(),
        'phone': user.phone,
        'branch': user.branch,
        'permissions': {
            'can_manage_users': user.can_manage_users,
            'can_view_audit_logs': user.can_view_audit_logs,
            'can_manage_settings': user.can_manage_settings,
            'can_manage_hajis': user.can_manage_hajis,
            'can_bulk_import': user.can_bulk_import,
            'can_delete_hajis': user.can_delete_hajis,
            'can_manage_operations': user.can_manage_operations,
            'can_manage_packages': user.can_manage_packages,
            'can_manage_agents': user.can_manage_agents,
            'can_view_agents': user.can_view_agents,
            'can_manage_payments': user.can_manage_payments,
            'can_reverse_payments': user.can_reverse_payments,
            'can_view_reports': user.can_view_reports,
            'can_view_sensitive_identity': user.can_view_sensitive_identity,
            'can_upload_identity_docs': user.can_upload_identity_docs,
            'can_view_agreements': user.can_view_agreements,
            'can_manage_agreements': user.can_manage_agreements,
            'can_delete_agreements': user.can_delete_agreements,
            'can_share_agreements': user.can_share_agreements,
            'can_verify_welcome_kit': user.can_verify_welcome_kit,
            'can_view_welcome_kit_reports': user.can_view_welcome_kit_reports,
            'can_authorize_welcome_kit_exception': user.can_authorize_welcome_kit_exception,
        },
    }


def serialize_package(pkg: Package) -> dict:
    return {
        'id': pkg.pk,
        'name': pkg.name,
        'category': pkg.category,
        'category_display': pkg.get_category_display(),
        'duration': pkg.duration,
        'standard_rate': str(pkg.standard_rate),
        'description': pkg.description,
        'is_active': pkg.is_active,
        'created_at': pkg.created_at.isoformat() if pkg.created_at else None,
        'updated_at': pkg.updated_at.isoformat() if pkg.updated_at else None,
    }


def serialize_agent(agent: Agent) -> dict:
    return {
        'id': agent.pk,
        'serial_number': agent.serial_number,
        'agent_id': agent.agent_id,
        'name': agent.name,
        'contact_number': agent.contact_number,
        'alternate_contact_number': agent.alternate_contact_number,
        'email': agent.email,
        'address': agent.address,
        'agency_name': agent.agency_name,
        'is_active': agent.is_active,
        'remarks': agent.remarks,
        'created_at': agent.created_at.isoformat() if agent.created_at else None,
    }


def serialize_booking(booking: Booking | None) -> dict | None:
    if not booking:
        return None
    return {
        'id': booking.pk,
        'haji_id': booking.haji_id,
        'package_id': booking.package_id,
        'package_name': booking.package_name_snapshot or (booking.package.name if booking.package_id else ''),
        'package_rate': str(booking.package_rate_snapshot),
        'agreement_amount': str(booking.agreement_amount),
        'room_sharing': booking.room_sharing,
        'booking_date': booking.booking_date.isoformat() if booking.booking_date else None,
        'booking_remarks': booking.booking_remarks,
        'total_paid': str(booking.total_paid),
        'pending_amount': str(booking.pending_amount),
        'pending_receivable': str(booking.pending_receivable),
        'payment_status': booking.payment_status,
        'payment_status_display': booking.get_payment_status_display(),
        'agent': serialize_agent(booking.agent) if booking.agent_id else None,
    }


def serialize_haji_summary(haji: Haji, user, booking: Booking | None = None, request=None) -> dict:
    active_booking = booking or haji.bookings.filter(is_active=True).select_related('package', 'agent').first()
    can_sensitive = bool(getattr(user, 'can_view_sensitive_identity', False))
    return {
        'id': haji.pk,
        'serial_number': haji.serial_number,
        'registration_number': f'HAJ-{haji.serial_number:04d}',
        'full_name': haji.full_name,
        'surname': haji.surname,
        'display_name': haji.display_name,
        'photo_url': _abs_url(request, haji.photo),
        'contact_number': haji.contact_number if can_sensitive else mask_mobile_number(haji.contact_number),
        'email': haji.email,
        'city': haji.city,
        'state': haji.state,
        'passport_number_masked': mask_passport_number(haji.passport_number) if haji.passport_number else '',
        'passport_expiry_date': haji.passport_expiry_date.isoformat() if haji.passport_expiry_date else None,
        'is_vaccinated': haji.is_vaccinated,
        'welcome_kit_received': haji.welcome_kit_received,
        'aadhaar_linked_status': haji.aadhaar_linked_status,
        'pan_linked_status': haji.pan_linked_status,
        'tentative_departure_date': haji.tentative_departure_date.isoformat() if haji.tentative_departure_date else None,
        'tentative_arrival_date': haji.tentative_arrival_date.isoformat() if haji.tentative_arrival_date else None,
        'departure_place': haji.departure_place,
        'arrival_place': haji.arrival_place,
        'booking': serialize_booking(active_booking),
        'created_at': haji.created_at.isoformat() if haji.created_at else None,
    }


def serialize_haji_detail(haji: Haji, user, request=None, include_sensitive: bool = False) -> dict:
    can_sensitive = bool(getattr(user, 'can_view_sensitive_identity', False)) and include_sensitive
    active_booking = haji.bookings.filter(is_active=True).select_related('package', 'agent').first()
    raw_aadhaar = haji.decrypted_aadhaar if can_sensitive else ''
    return {
        **serialize_haji_summary(haji, user, booking=active_booking, request=request),
        'given_name': haji.given_name,
        'date_of_birth': haji.date_of_birth.isoformat() if haji.date_of_birth else None,
        'place_of_birth': haji.place_of_birth,
        'gender': haji.gender,
        'nationality': haji.nationality,
        'father_name': haji.father_name,
        'parent_spouse_name': haji.parent_spouse_name,
        'mother_name': haji.mother_name,
        'contact_number': haji.contact_number,
        'emergency_contact_number': haji.emergency_contact_number,
        'address': {
            'house_number': haji.house_number,
            'floor_number': haji.floor_number,
            'street_building': haji.street_building,
            'area_locality': haji.area_locality,
            'city': haji.city,
            'district': haji.district,
            'state': haji.state,
            'pin_code': haji.pin_code,
            'country': haji.country,
            'full_address': haji.full_address,
            'formatted': haji.formatted_address,
        },
        'identity': {
            'passport_number': haji.passport_number if getattr(user, 'can_view_sensitive_identity', False) else mask_passport_number(haji.passport_number),
            'passport_number_masked': mask_passport_number(haji.passport_number) if haji.passport_number else '',
            'passport_holder_name': haji.passport_holder_name,
            'passport_type': haji.passport_type,
            'passport_issuing_authority': haji.passport_issuing_authority,
            'passport_issue_date': haji.passport_issue_date.isoformat() if haji.passport_issue_date else None,
            'passport_issue_place': haji.passport_issue_place,
            'passport_expiry_date': haji.passport_expiry_date.isoformat() if haji.passport_expiry_date else None,
            'pan_number': haji.pan_number if getattr(user, 'can_view_sensitive_identity', False) else mask_pan_number(haji.pan_number),
            'pan_number_masked': mask_pan_number(haji.pan_number) if haji.pan_number else '',
            'pan_holder_name': haji.pan_holder_name,
            'pan_father_name': haji.pan_father_name,
            'pan_dob': haji.pan_dob.isoformat() if haji.pan_dob else None,
            'pan_verification_status': haji.pan_verification_status,
            'pan_linked_status': haji.pan_linked_status,
            'aadhaar_number_masked': f'XXXX XXXX {haji.aadhaar_last4}' if haji.aadhaar_last4 else (mask_aadhaar_number(haji.aadhaar_number) if haji.aadhaar_number else ''),
            'aadhaar_number': raw_aadhaar if can_sensitive else '',
            'aadhaar_last4': haji.aadhaar_last4,
            'aadhaar_holder_name': haji.aadhaar_holder_name,
            'aadhaar_dob': haji.aadhaar_dob.isoformat() if haji.aadhaar_dob else None,
            'aadhaar_year_of_birth': haji.aadhaar_year_of_birth,
            'aadhaar_gender': haji.aadhaar_gender,
            'aadhaar_address': haji.aadhaar_address,
            'aadhaar_verification_status': haji.aadhaar_verification_status,
            'aadhaar_linked_status': haji.aadhaar_linked_status,
        },
        'operations': {
            'is_vaccinated': haji.is_vaccinated,
            'vaccination_date': haji.vaccination_date.isoformat() if haji.vaccination_date else None,
            'vaccination_remarks': haji.vaccination_remarks,
            'welcome_kit_received': haji.welcome_kit_received,
            'welcome_kit_date': haji.welcome_kit_date.isoformat() if haji.welcome_kit_date else None,
            'welcome_kit_handed_by': haji.welcome_kit_handed_by,
            'welcome_kit_remarks': haji.welcome_kit_remarks,
            'departure_place': haji.departure_place,
            'arrival_place': haji.arrival_place,
            'tentative_departure_date': haji.tentative_departure_date.isoformat() if haji.tentative_departure_date else None,
            'tentative_arrival_date': haji.tentative_arrival_date.isoformat() if haji.tentative_arrival_date else None,
        },
    }


def serialize_payment(txn: PaymentTransaction) -> dict:
    receipt = getattr(txn, 'receipt', None)
    return {
        'id': txn.pk,
        'sr_no': txn.sr_no,
        'booking_id': txn.booking_id,
        'haji_id': txn.haji_id,
        'haji_name': txn.haji.display_name,
        'haji_serial': txn.haji.serial_number,
        'package_name': txn.booking.package_name_snapshot if txn.booking_id else '',
        'payment_mode': txn.payment_mode,
        'payment_mode_display': txn.get_payment_mode_display(),
        'transaction_date': txn.transaction_date.isoformat() if txn.transaction_date else None,
        'reference_no': txn.reference_no,
        'amount': str(txn.amount),
        'amount_in_words': amount_to_indian_words(txn.amount),
        'remarks': txn.remarks,
        'status': txn.status,
        'status_display': txn.get_status_display(),
        'reversal_reason': txn.reversal_reason,
        'receipt_number': receipt.receipt_number if receipt else f'RCP-{txn.sr_no:05d}',
        'booking_summary': {
            'agreement_amount': str(txn.booking.agreement_amount),
            'total_paid': str(txn.booking.total_paid),
            'pending_amount': str(txn.booking.pending_amount),
            'payment_status': txn.booking.payment_status,
        } if txn.booking_id else None,
        'created_by': txn.created_by.display_name if txn.created_by_id else '',
        'created_at': txn.created_at.isoformat() if txn.created_at else None,
    }


def serialize_document(doc: HajiDocument) -> dict:
    ext = doc.latest_extraction
    return {
        'id': doc.pk,
        'haji_id': doc.haji_id,
        'haji_name': doc.haji.display_name if doc.haji_id else '',
        'draft_key': doc.draft_key,
        'document_type': doc.document_type,
        'document_type_display': doc.get_document_type_display(),
        'title': doc.display_title,
        'original_filename': doc.original_filename,
        'mime_type': doc.mime_type,
        'file_size': doc.file_size,
        'is_image': doc.is_image,
        'is_pdf': doc.is_pdf,
        'processing_status': doc.processing_status,
        'ocr_status': doc.ocr_status,
        'ocr_error': doc.ocr_error,
        'latest_extraction_id': ext.pk if ext else None,
        'latest_extraction_status': ext.verification_status if ext else None,
        'uploaded_by': doc.uploaded_by.display_name if doc.uploaded_by_id else '',
        'uploaded_at': doc.uploaded_at.isoformat() if doc.uploaded_at else None,
    }


def serialize_agreement(agr: ModelAgreement) -> dict:
    return {
        'id': agr.pk,
        'agreement_id': agr.agreement_id,
        'haji_id': agr.haji_id,
        'haji_name': agr.haji.display_name if agr.haji_id else '',
        'haji_email': agr.haji.email if agr.haji_id else '',
        'haji_registration_number': agr.haji_registration_number,
        'title': agr.title,
        'agreement_number': agr.agreement_number,
        'agreement_date': agr.agreement_date.isoformat() if agr.agreement_date else None,
        'original_filename': agr.original_filename,
        'file_size': agr.file_size,
        'description': agr.description,
        'status': agr.status,
        'uploaded_by': agr.uploaded_by.display_name if agr.uploaded_by_id else '',
        'created_at': agr.created_at.isoformat() if agr.created_at else None,
        'updated_at': agr.updated_at.isoformat() if agr.updated_at else None,
        'revisions_count': agr.revisions.count(),
        'emails_count': agr.email_logs.count(),
    }


def serialize_visa(visa: HajiVisa) -> dict:
    return {
        'id': visa.pk,
        'haji_id': visa.haji_id,
        'haji_name': visa.haji.display_name if visa.haji_id else '',
        'source_document_id': visa.source_document_id,
        'visa_number': visa.visa_number,
        'visa_holder_name': visa.visa_holder_name,
        'passport_number': mask_passport_number(visa.passport_number) if visa.passport_number else '',
        'visa_type': visa.visa_type,
        'visa_category': visa.visa_category,
        'visa_issue_date': visa.visa_issue_date.isoformat() if visa.visa_issue_date else None,
        'visa_expiry_date': visa.visa_expiry_date.isoformat() if visa.visa_expiry_date else None,
        'entry_type': visa.entry_type,
        'duration_of_stay': visa.duration_of_stay,
        'issuing_authority': visa.issuing_authority,
        'visa_status': visa.visa_status,
        'remarks': visa.remarks,
        'verification_status': visa.verification_status,
        'updated_at': visa.updated_at.isoformat() if visa.updated_at else None,
    }


def serialize_ticket(ticket: HajiFlightTicket) -> dict:
    return {
        'id': ticket.pk,
        'haji_id': ticket.haji_id,
        'haji_name': ticket.haji.display_name if ticket.haji_id else '',
        'source_document_id': ticket.source_document_id,
        'passenger_name': ticket.passenger_name,
        'ticket_number': ticket.ticket_number,
        'pnr': ticket.pnr,
        'airline_name': ticket.airline_name,
        'airline_code': ticket.airline_code,
        'flight_number': ticket.flight_number,
        'departure_airport': ticket.departure_airport,
        'arrival_airport': ticket.arrival_airport,
        'departure_date': ticket.departure_date.isoformat() if ticket.departure_date else None,
        'departure_time': ticket.departure_time,
        'arrival_date': ticket.arrival_date.isoformat() if ticket.arrival_date else None,
        'arrival_time': ticket.arrival_time,
        'return_flight_details': ticket.return_flight_details,
        'segments': ticket.segments_json,
        'baggage_allowance': ticket.baggage_allowance,
        'seat_number': ticket.seat_number,
        'ticket_issue_date': ticket.ticket_issue_date.isoformat() if ticket.ticket_issue_date else None,
        'ticket_status': ticket.ticket_status,
        'verification_status': ticket.verification_status,
        'updated_at': ticket.updated_at.isoformat() if ticket.updated_at else None,
    }


def serialize_insurance(ins: HajiTravelInsurance) -> dict:
    return {
        'id': ins.pk,
        'haji_id': ins.haji_id,
        'haji_name': ins.haji.display_name if ins.haji_id else '',
        'source_document_id': ins.source_document_id,
        'insurance_provider': ins.insurance_provider,
        'policy_number': ins.policy_number,
        'policy_holder_name': ins.policy_holder_name,
        'passport_number': mask_passport_number(ins.passport_number) if ins.passport_number else '',
        'policy_type': ins.policy_type,
        'policy_start_date': ins.policy_start_date.isoformat() if ins.policy_start_date else None,
        'policy_end_date': ins.policy_end_date.isoformat() if ins.policy_end_date else None,
        'coverage_amount': ins.coverage_amount,
        'coverage_currency': ins.coverage_currency,
        'emergency_assistance_number': ins.emergency_assistance_number,
        'insurance_issue_date': ins.insurance_issue_date.isoformat() if ins.insurance_issue_date else None,
        'insurance_status': ins.insurance_status,
        'verification_status': ins.verification_status,
        'updated_at': ins.updated_at.isoformat() if ins.updated_at else None,
    }


def serialize_welcome_kit(handover: WelcomeKitHandover) -> dict:
    haji = handover.haji
    latest_attempt = handover.otp_attempts.order_by('-created_at').first()
    return {
        'id': handover.pk,
        'haji_id': haji.pk,
        'haji_name': haji.display_name,
        'registration_number': f'HAJ-{haji.serial_number:04d}',
        'masked_mobile': handover.masked_mobile or mask_mobile_number(haji.contact_number),
        'has_valid_mobile': bool(haji.contact_number),
        'status': handover.handover_status,
        'status_display': handover.get_handover_status_display(),
        'otp_verification_status': handover.otp_status,
        'otp_expires_at': latest_attempt.expires_at.isoformat() if (latest_attempt and getattr(latest_attempt, 'expires_at', None)) else None,
        'otp_resend_available_at': None,
        'handover_datetime': handover.delivered_at.isoformat() if handover.delivered_at else None,
        'handed_over_by': handover.handed_over_by.display_name if handover.handed_over_by_id else (haji.welcome_kit_handed_by or ''),
        'is_offline_exception': handover.is_exception_handover,
        'offline_exception_reason': handover.exception_reason,
        'remarks': handover.remarks,
    }
