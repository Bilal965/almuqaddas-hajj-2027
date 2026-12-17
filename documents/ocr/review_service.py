"""Document field schemas, conflict highlighting, field-level verification, and confirmed CRM persistence."""
import datetime
import re
from decimal import Decimal, InvalidOperation
from django.utils import timezone

from audit.utils import log_audit_event
from documents.models import DocumentExtraction, DocumentFieldExtraction, HajiDocument
from hajis.models import Haji, HajiFlightTicket, HajiTravelInsurance, HajiVisa
from hajis.validators import (
    normalize_aadhaar,
    normalize_pan,
    normalize_passport,
)

# (field_key, label, input_type)
DOCUMENT_FIELD_SPECS: dict[str, list[tuple[str, str, str]]] = {
    'PASSPORT_FRONT': [
        ('passport_number', 'Passport Number', 'text'),
        ('passport_holder_name', 'Full Holder Name', 'text'),
        ('full_name', 'Given / First Name', 'text'),
        ('surname', 'Surname', 'text'),
        ('father_name', "Father's Name", 'text'),
        ('mother_name', "Mother's Name", 'text'),
        ('date_of_birth', 'Date of Birth', 'date'),
        ('place_of_birth', 'Place of Birth', 'text'),
        ('gender', 'Gender', 'text'),
        ('nationality', 'Nationality', 'text'),
        ('passport_type', 'Passport Type', 'text'),
        ('passport_issue_date', 'Date of Issue', 'date'),
        ('passport_issue_place', 'Place of Issue', 'text'),
        ('passport_issuing_authority', 'Issuing Authority', 'text'),
        ('passport_expiry_date', 'Date of Expiry', 'date'),
    ],
    'PASSPORT_BACK': [
        ('father_name', "Father's Name", 'text'),
        ('mother_name', "Mother's Name", 'text'),
        ('parent_spouse_name', 'Parent / Spouse Name', 'text'),
        ('house_number', 'House Number / Name', 'text'),
        ('floor_number', 'Floor Number', 'text'),
        ('street_building', 'Street / Building', 'text'),
        ('area_locality', 'Area / Locality', 'text'),
        ('city', 'City', 'text'),
        ('district', 'District', 'text'),
        ('state', 'State', 'text'),
        ('pin_code', 'PIN Code', 'text'),
        ('country', 'Country', 'text'),
    ],
    'PAN_CARD': [
        ('pan_number', 'PAN Number', 'text'),
        ('pan_holder_name', 'Name as per PAN', 'text'),
        ('pan_father_name', "Father's Name", 'text'),
        ('pan_dob', 'Date of Birth', 'date'),
        ('document_type_label', 'Document Type', 'text'),
    ],
    'AADHAAR_FRONT': [
        ('aadhaar_number', 'Aadhaar Number', 'text'),
        ('aadhaar_holder_name', 'Name as per Aadhaar', 'text'),
        ('aadhaar_dob', 'Date of Birth', 'date'),
        ('aadhaar_year_of_birth', 'Year of Birth', 'text'),
        ('aadhaar_gender', 'Gender', 'text'),
        ('country', 'Country', 'text'),
        ('document_type_label', 'Document Type', 'text'),
    ],
    'AADHAAR_BACK': [
        ('aadhaar_number', 'Aadhaar Number', 'text'),
        ('house_number', 'House Number / Name', 'text'),
        ('floor_number', 'Floor Number', 'text'),
        ('street_building', 'Street / Building', 'text'),
        ('area_locality', 'Area / Locality', 'text'),
        ('city', 'City', 'text'),
        ('district', 'District', 'text'),
        ('state', 'State', 'text'),
        ('pin_code', 'PIN Code', 'text'),
        ('country', 'Country', 'text'),
    ],
    'VISA': [
        ('visa_number', 'Visa Number', 'text'),
        ('visa_holder_name', 'Visa Holder Name', 'text'),
        ('passport_number', 'Passport Number', 'text'),
        ('visa_type', 'Visa Type', 'text'),
        ('visa_category', 'Visa Category', 'text'),
        ('visa_issue_date', 'Visa Issue Date', 'date'),
        ('visa_expiry_date', 'Visa Expiry Date', 'date'),
        ('entry_type', 'Entry Type', 'text'),
        ('duration_of_stay', 'Duration of Stay', 'text'),
        ('visa_issuing_authority', 'Visa Issuing Authority', 'text'),
        ('visa_status', 'Visa Status', 'text'),
        ('visa_remarks', 'Visa Remarks', 'textarea'),
    ],
    'FLIGHT_TICKET': [
        ('passenger_name', 'Passenger Name', 'text'),
        ('ticket_number', 'Ticket Number', 'text'),
        ('pnr', 'PNR / Booking Reference', 'text'),
        ('airline_name', 'Airline Name', 'text'),
        ('airline_code', 'Airline Code', 'text'),
        ('flight_number', 'Flight Number', 'text'),
        ('departure_airport', 'Departure Airport', 'text'),
        ('arrival_airport', 'Arrival Airport', 'text'),
        ('departure_date', 'Departure Date', 'date'),
        ('departure_time', 'Departure Time', 'text'),
        ('arrival_date', 'Arrival Date', 'date'),
        ('arrival_time', 'Arrival Time', 'text'),
        ('return_flight_details', 'Return Flight Details', 'textarea'),
        ('baggage_allowance', 'Baggage Allowance', 'text'),
        ('seat_number', 'Seat Number', 'text'),
        ('ticket_issue_date', 'Ticket Issue Date', 'date'),
        ('ticket_status', 'Ticket Status', 'text'),
    ],
    'INSURANCE': [
        ('insurance_provider', 'Insurance Provider', 'text'),
        ('policy_number', 'Policy Number', 'text'),
        ('policy_holder_name', 'Policy Holder Name', 'text'),
        ('passport_number', 'Passport Number', 'text'),
        ('policy_type', 'Policy Type', 'text'),
        ('policy_start_date', 'Policy Start Date', 'date'),
        ('policy_end_date', 'Policy End Date', 'date'),
        ('coverage_amount', 'Coverage Amount', 'text'),
        ('coverage_currency', 'Coverage Currency', 'text'),
        ('emergency_assistance_number', 'Emergency Assistance Number', 'text'),
        ('insurance_issue_date', 'Insurance Issue Date', 'date'),
        ('insurance_status', 'Insurance Status', 'text'),
    ],
    'AGREEMENT': [
        ('haji_name', 'Haji Name', 'text'),
        ('registration_number', 'Registration Number', 'text'),
        ('agreement_number', 'Agreement Number', 'text'),
        ('agreement_date', 'Agreement Date', 'date'),
        ('package_name', 'Package Name', 'text'),
        ('departure_date', 'Departure Date', 'date'),
        ('package_amount', 'Package Amount', 'text'),
        ('advance_payment', 'Advance Payment', 'text'),
        ('remaining_balance', 'Remaining Balance', 'text'),
        ('terms_and_conditions', 'Terms & Conditions', 'textarea'),
    ],
}
DOCUMENT_FIELD_SPECS['PASSPORT'] = DOCUMENT_FIELD_SPECS['PASSPORT_FRONT']
DOCUMENT_FIELD_SPECS['AADHAAR'] = DOCUMENT_FIELD_SPECS['AADHAAR_FRONT']


def _parse_date_safe(val: str) -> datetime.date | None:
    raw = (val or '').strip()
    if not raw:
        return None
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d-%b-%Y', '%d %b %Y'):
        try:
            return datetime.datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _mask_aadhaar_value(val: str) -> str:
    digits = re.sub(r'\D', '', val or '')
    if len(digits) == 12:
        return f'XXXXXXXX{digits[-4:]}'
    if val and len(val) > 4:
        return ('X' * max(0, len(val) - 4)) + val[-4:]
    return val or ''


def sync_field_extractions(doc: HajiDocument, extraction: DocumentExtraction, fields: dict, confs: dict):
    """Create normalized field-level DocumentFieldExtraction audit records (masking Aadhaar strictly)."""
    effective_type = doc.document_type if doc.document_type in DOCUMENT_FIELD_SPECS else (extraction.detected_document_type or 'OTHER')
    specs = DOCUMENT_FIELD_SPECS.get(effective_type, [])
    if not specs:
        return

    existing_items = []
    for fname, flabel, _ in specs:
        raw_val = fields.get(fname, '')
        val_str = str(raw_val).strip() if raw_val not in (None, '') else ''
        if fname == 'aadhaar_number' and val_str:
            val_str = _mask_aadhaar_value(val_str)
        existing_items.append(
            DocumentFieldExtraction(
                extraction=extraction,
                document=doc,
                field_name=fname,
                field_label=flabel,
                extracted_value=val_str,
                confirmed_value='',
                confidence_score=float(confs.get(fname, 0.0) or 0.0) if val_str else 0.0,
                verification_status=DocumentFieldExtraction.STATUS_PENDING_REVIEW,
            )
        )
    DocumentFieldExtraction.objects.bulk_create(existing_items)


def _get_existing_haji_field_value(doc_type: str, field_name: str, target_haji: Haji | None, can_view_sensitive: bool) -> str:
    if not target_haji:
        return ''
    if field_name == 'aadhaar_number':
        return target_haji.get_aadhaar(masked=not can_view_sensitive) or ''

    direct_map = {
        'passport_number': 'passport_number',
        'passport_holder_name': 'passport_holder_name',
        'full_name': 'full_name',
        'surname': 'surname',
        'father_name': 'father_name',
        'mother_name': 'mother_name',
        'parent_spouse_name': 'parent_spouse_name',
        'date_of_birth': 'date_of_birth',
        'place_of_birth': 'place_of_birth',
        'gender': 'gender',
        'nationality': 'nationality',
        'passport_type': 'passport_type',
        'passport_issue_date': 'passport_issue_date',
        'passport_issue_place': 'passport_issue_place',
        'passport_issuing_authority': 'passport_issuing_authority',
        'passport_expiry_date': 'passport_expiry_date',
        'house_number': 'house_number',
        'floor_number': 'floor_number',
        'street_building': 'street_building',
        'area_locality': 'area_locality',
        'city': 'city',
        'district': 'district',
        'state': 'state',
        'pin_code': 'pin_code',
        'country': 'country',
        'pan_number': 'pan_number',
        'pan_holder_name': 'pan_holder_name',
        'pan_father_name': 'pan_father_name',
        'pan_dob': 'pan_dob',
        'aadhaar_holder_name': 'aadhaar_holder_name',
        'aadhaar_dob': 'aadhaar_dob',
        'aadhaar_year_of_birth': 'aadhaar_year_of_birth',
        'aadhaar_gender': 'aadhaar_gender',
        'aadhaar_address': 'aadhaar_address',
    }
    if field_name in direct_map:
        val = getattr(target_haji, direct_map[field_name], '')
        if isinstance(val, datetime.date):
            return val.isoformat()
        return str(val or '')
    if doc_type == 'VISA':
        v = target_haji.visas.first()
        if v:
            attr = 'issuing_authority' if field_name == 'visa_issuing_authority' else ('remarks' if field_name == 'visa_remarks' else field_name)
            val = getattr(v, attr, '')
            return val.isoformat() if isinstance(val, datetime.date) else str(val or '')
    elif doc_type == 'FLIGHT_TICKET':
        t = target_haji.flight_tickets.first()
        if t:
            val = getattr(t, field_name, '')
            return val.isoformat() if isinstance(val, datetime.date) else str(val or '')
    elif doc_type == 'INSURANCE':
        ins = target_haji.insurance_policies.first()
        if ins:
            val = getattr(ins, field_name, '')
            return val.isoformat() if isinstance(val, datetime.date) else str(val or '')
    return ''


def build_review_rows(doc: HajiDocument, extraction: DocumentExtraction | None, target_haji: Haji | None = None, can_view_sensitive: bool = False) -> list[dict]:
    """Build highlighted field rows (extracted, missing, low_confidence, conflict) for the Review UI."""
    effective_type = doc.document_type if doc.document_type in DOCUMENT_FIELD_SPECS else (
        (extraction.detected_document_type if extraction else '') or 'OTHER'
    )
    specs = DOCUMENT_FIELD_SPECS.get(effective_type, [])
    fields = extraction.get_merged_fields(include_sensitive=can_view_sensitive) if extraction else {}
    confs = (extraction.confidence_data or {}) if extraction else {}
    item_map = {it.field_name: it for it in extraction.field_items.all()} if extraction else {}

    rows = []
    for fname, label, input_type in specs:
        raw_val = fields.get(fname, '')
        val_str = str(raw_val).strip() if raw_val not in (None, '') else ''
        item = item_map.get(fname)
        conf_meta = confs.get(fname, {})
        conf = float(conf_meta.get('confidence', item.confidence_score if item else 0.0) or 0.0)

        # Always show masked Aadhaar in default display while allowing authorized edit if explicitly provided
        display_val = _mask_aadhaar_value(val_str) if (fname == 'aadhaar_number' and not can_view_sensitive) else val_str
        current_val = _get_existing_haji_field_value(effective_type, fname, target_haji, can_view_sensitive)

        has_conflict = bool(
            current_val
            and display_val
            and current_val.strip().lower() != display_val.strip().lower()
            and not (fname == 'aadhaar_number' and display_val.endswith(current_val[-4:]))
        )

        if not display_val:
            highlight = 'missing'
            highlight_label = 'Missing'
        elif has_conflict:
            highlight = 'conflict'
            highlight_label = 'Conflicts with Existing'
        elif conf and conf < 0.75:
            highlight = 'low_confidence'
            highlight_label = 'Low Confidence'
        else:
            highlight = 'extracted'
            highlight_label = 'Extracted'

        rows.append({
            'field_name': fname,
            'label': label,
            'input_type': input_type,
            'value': display_val,
            'extracted_value': display_val,
            'existing_value': current_val,
            'confidence': round(conf, 3),
            'confidence_pct': int(round(conf * 100)) if conf else 0,
            'highlight': highlight,
            'highlight_label': highlight_label,
            'has_conflict': has_conflict,
            'verification_status': item.verification_status if item else (extraction.verification_status if extraction else 'PENDING_REVIEW'),
            'is_aadhaar': fname == 'aadhaar_number',
        })
    return rows


def confirm_and_apply_extraction(
    doc: HajiDocument,
    extraction: DocumentExtraction,
    submitted_data: dict,
    target_haji: Haji | None,
    user,
    *,
    action: str = 'confirm',
    request=None,
) -> dict:
    """
    Confirm (or reject) extracted OCR data and persist verified fields only after explicit user action.
    Never automatically marks official KYC verification flags as YES and never overwrites financial records.
    """
    now = timezone.now()
    if action == 'reject':
        extraction.verification_status = DocumentExtraction.VERIFY_REJECTED
        extraction.verified_by = user
        extraction.verified_at = now
        extraction.save(update_fields=['verification_status', 'verified_by', 'verified_at', 'updated_at'])
        extraction.field_items.update(
            verification_status=DocumentFieldExtraction.STATUS_REJECTED,
            verified_by=user,
            verified_at=now,
        )
        doc.processing_status = HajiDocument.PROC_NEEDS_REVIEW
        doc.ocr_status = HajiDocument.OCR_NEEDS_REVIEW
        doc.save(update_fields=['processing_status', 'ocr_status'])
        log_audit_event(
            action='OCR_REJECTED',
            model_name='DocumentExtraction',
            object_id=extraction.pk,
            object_repr=str(doc),
            notes=f'Rejected OCR extraction for doc_id={doc.pk}',
            request=request,
        )
        return {'status': 'rejected'}

    effective_type = doc.document_type if doc.document_type in DOCUMENT_FIELD_SPECS else (extraction.detected_document_type or 'OTHER')
    specs = DOCUMENT_FIELD_SPECS.get(effective_type, [])
    orig_fields = extraction.get_merged_fields(include_sensitive=user.can_view_sensitive_identity)

    confirmed_values: dict[str, str] = {}
    any_corrected = False
    field_items = {it.field_name: it for it in extraction.field_items.all()}

    for fname, flabel, _ in specs:
        new_val = (submitted_data.get(fname) or '').strip()
        orig_val = str(orig_fields.get(fname, '') or '').strip()

        # Preserve full Aadhaar value if user kept the masked representation unchanged
        if fname == 'aadhaar_number' and new_val.upper().startswith('X') and orig_val and not orig_val.upper().startswith('X'):
            if new_val[-4:] == orig_val[-4:]:
                new_val = orig_val

        confirmed_values[fname] = new_val
        stored_val = _mask_aadhaar_value(new_val) if (fname == 'aadhaar_number' and new_val) else new_val
        orig_stored = _mask_aadhaar_value(orig_val) if (fname == 'aadhaar_number' and orig_val) else orig_val

        if not new_val and not orig_val:
            continue

        if stored_val != orig_stored:
            f_status = DocumentFieldExtraction.STATUS_CORRECTED_MANUALLY
            any_corrected = True
        else:
            f_status = DocumentFieldExtraction.STATUS_CONFIRMED

        item = field_items.get(fname)
        if item:
            item.confirmed_value = stored_val
            item.verification_status = f_status
            item.verified_by = user
            item.verified_at = now
            item.save(update_fields=['confirmed_value', 'verification_status', 'verified_by', 'verified_at'])
        else:
            DocumentFieldExtraction.objects.create(
                extraction=extraction,
                document=doc,
                field_name=fname,
                field_label=flabel,
                extracted_value=orig_stored,
                confirmed_value=stored_val,
                confidence_score=float((extraction.confidence_data or {}).get(fname, {}).get('confidence', 0.8) or 0.8),
                verification_status=f_status,
                verified_by=user,
                verified_at=now,
            )

    # Update extraction & document status
    extraction.verification_status = (
        DocumentExtraction.VERIFY_CORRECTED_MANUALLY if any_corrected else DocumentExtraction.VERIFY_CONFIRMED
    )
    extraction.verified_by = user
    extraction.verified_at = now
    conf_meta = dict(extraction.confidence_data or {})
    for k, val in confirmed_values.items():
        if val:
            entry = dict(conf_meta.get(k) or {})
            entry['status'] = 'GREEN'
            entry['verified_by'] = user.display_name
            entry['verified_at'] = now.isoformat()
            conf_meta[k] = entry
    extraction.confidence_data = conf_meta
    extraction.save(update_fields=['verification_status', 'verified_by', 'verified_at', 'confidence_data', 'updated_at'])

    if target_haji and doc.haji_id != target_haji.pk:
        doc.haji = target_haji
        doc.draft_key = ''
    doc.processing_status = HajiDocument.PROC_COMPLETED
    doc.ocr_status = HajiDocument.OCR_COMPLETED
    doc.save(update_fields=['haji', 'draft_key', 'processing_status', 'ocr_status'])

    if target_haji:
        _apply_confirmed_values_to_haji(
            doc=doc,
            effective_type=effective_type,
            confirmed_values=confirmed_values,
            orig_fields=orig_fields,
            target_haji=target_haji,
            user=user,
            review_status=HajiVisa.REVIEW_CORRECTED if any_corrected else HajiVisa.REVIEW_CONFIRMED,
            now=now,
        )

    log_audit_event(
        action='OCR_CONFIRMED',
        model_name='DocumentExtraction',
        object_id=extraction.pk,
        object_repr=f'{doc} -> {target_haji.formatted_serial if target_haji else "Unattached"}',
        notes=f'Confirmed {effective_type} extraction (corrected={any_corrected})',
        request=request,
    )
    return {'status': 'confirmed', 'corrected': any_corrected}


def _apply_confirmed_values_to_haji(
    *,
    doc: HajiDocument,
    effective_type: str,
    confirmed_values: dict,
    orig_fields: dict,
    target_haji: Haji,
    user,
    review_status: str,
    now,
):
    """Persist staff-confirmed fields cleanly into existing Haji models."""
    updated_haji_fields: set[str] = set()

    def _set_text(attr, val, upper=False):
        if val:
            target = val.upper() if upper else val
            setattr(target_haji, attr, target)
            updated_haji_fields.add(attr)

    def _set_date(attr, val):
        parsed = _parse_date_safe(val)
        if parsed:
            setattr(target_haji, attr, parsed)
            updated_haji_fields.add(attr)

    if effective_type in ('PASSPORT_FRONT', 'PASSPORT'):
        pp = confirmed_values.get('passport_number', '')
        if pp:
            try:
                norm_pp = normalize_passport(pp, country=confirmed_values.get('nationality') or target_haji.country or 'India')
            except Exception:
                norm_pp = re.sub(r'\s+', '', pp).upper()
            _set_text('passport_number', norm_pp)
        for attr in (
            'passport_holder_name', 'full_name', 'surname', 'father_name', 'mother_name',
            'place_of_birth', 'gender', 'nationality', 'passport_type',
            'passport_issue_place', 'passport_issuing_authority',
        ):
            _set_text(attr, confirmed_values.get(attr, ''))
        _set_date('date_of_birth', confirmed_values.get('date_of_birth', ''))
        _set_date('passport_issue_date', confirmed_values.get('passport_issue_date', ''))
        _set_date('passport_expiry_date', confirmed_values.get('passport_expiry_date', ''))

    elif effective_type == 'PASSPORT_BACK':
        for attr in (
            'father_name', 'mother_name', 'parent_spouse_name',
            'house_number', 'floor_number', 'street_building',
            'area_locality', 'city', 'district', 'state', 'pin_code', 'country',
        ):
            _set_text(attr, confirmed_values.get(attr, ''))

    elif effective_type == 'PAN_CARD':
        pan = confirmed_values.get('pan_number', '')
        if pan:
            try:
                _set_text('pan_number', normalize_pan(pan))
            except Exception:
                _set_text('pan_number', pan.upper())
        _set_text('pan_holder_name', confirmed_values.get('pan_holder_name', ''))
        _set_text('pan_father_name', confirmed_values.get('pan_father_name', ''))
        _set_date('pan_dob', confirmed_values.get('pan_dob', ''))
        if not target_haji.full_name and confirmed_values.get('pan_holder_name'):
            _set_text('full_name', confirmed_values['pan_holder_name'])
        if not target_haji.father_name and confirmed_values.get('pan_father_name'):
            _set_text('father_name', confirmed_values['pan_father_name'])

    elif effective_type in ('AADHAAR_FRONT', 'AADHAAR', 'AADHAAR_BACK'):
        aad = confirmed_values.get('aadhaar_number', '')
        if aad and not aad.upper().startswith('X'):
            try:
                norm_a = normalize_aadhaar(aad)
                target_haji.set_aadhaar(norm_a)
                updated_haji_fields.update({'aadhaar_number', 'aadhaar_hash', 'aadhaar_encrypted', 'aadhaar_last4'})
            except Exception:
                pass
        for attr in (
            'aadhaar_holder_name', 'aadhaar_year_of_birth', 'aadhaar_gender',
            'house_number', 'floor_number', 'street_building',
            'area_locality', 'city', 'district', 'state', 'pin_code', 'country',
        ):
            _set_text(attr, confirmed_values.get(attr, ''))
        _set_date('aadhaar_dob', confirmed_values.get('aadhaar_dob', ''))
        if effective_type == 'AADHAAR_BACK' and submitted_full_addr(orig_fields, doc):
            _set_text('aadhaar_address', submitted_full_addr(orig_fields, doc))

    elif effective_type == 'VISA':
        pp_val = confirmed_values.get('passport_number', '')
        HajiVisa.objects.update_or_create(
            source_document=doc,
            defaults={
                'haji': target_haji,
                'visa_number': confirmed_values.get('visa_number', ''),
                'visa_holder_name': confirmed_values.get('visa_holder_name', ''),
                'passport_number': pp_val.upper() if pp_val else '',
                'visa_type': confirmed_values.get('visa_type', ''),
                'visa_category': confirmed_values.get('visa_category', ''),
                'visa_issue_date': _parse_date_safe(confirmed_values.get('visa_issue_date', '')),
                'visa_expiry_date': _parse_date_safe(confirmed_values.get('visa_expiry_date', '')),
                'entry_type': confirmed_values.get('entry_type', ''),
                'duration_of_stay': confirmed_values.get('duration_of_stay', ''),
                'issuing_authority': confirmed_values.get('visa_issuing_authority', ''),
                'visa_status': confirmed_values.get('visa_status', ''),
                'remarks': confirmed_values.get('visa_remarks', ''),
                'verification_status': review_status,
                'confirmed_by': user,
                'confirmed_at': now,
            },
        )

    elif effective_type == 'FLIGHT_TICKET':
        dep_date = _parse_date_safe(confirmed_values.get('departure_date', ''))
        arr_date = _parse_date_safe(confirmed_values.get('arrival_date', ''))
        HajiFlightTicket.objects.update_or_create(
            source_document=doc,
            defaults={
                'haji': target_haji,
                'passenger_name': confirmed_values.get('passenger_name', ''),
                'ticket_number': confirmed_values.get('ticket_number', ''),
                'pnr': confirmed_values.get('pnr', '').upper(),
                'airline_name': confirmed_values.get('airline_name', ''),
                'airline_code': confirmed_values.get('airline_code', '').upper(),
                'flight_number': confirmed_values.get('flight_number', '').upper(),
                'departure_airport': confirmed_values.get('departure_airport', ''),
                'arrival_airport': confirmed_values.get('arrival_airport', ''),
                'departure_date': dep_date,
                'departure_time': confirmed_values.get('departure_time', ''),
                'arrival_date': arr_date,
                'arrival_time': confirmed_values.get('arrival_time', ''),
                'return_flight_details': confirmed_values.get('return_flight_details', ''),
                'segments_json': orig_fields.get('segments_json') or [],
                'baggage_allowance': confirmed_values.get('baggage_allowance', ''),
                'seat_number': confirmed_values.get('seat_number', ''),
                'ticket_issue_date': _parse_date_safe(confirmed_values.get('ticket_issue_date', '')),
                'ticket_status': confirmed_values.get('ticket_status', ''),
                'verification_status': review_status,
                'confirmed_by': user,
                'confirmed_at': now,
            },
        )
        # Only populate blank tentative travel fields (never silently overwrite existing values)
        if not target_haji.departure_place and confirmed_values.get('departure_airport'):
            _set_text('departure_place', confirmed_values['departure_airport'])
        if not target_haji.arrival_place and confirmed_values.get('arrival_airport'):
            _set_text('arrival_place', confirmed_values['arrival_airport'])
        if not target_haji.tentative_departure_date and dep_date:
            target_haji.tentative_departure_date = dep_date
            updated_haji_fields.add('tentative_departure_date')
        if not target_haji.tentative_arrival_date and arr_date:
            target_haji.tentative_arrival_date = arr_date
            updated_haji_fields.add('tentative_arrival_date')

    elif effective_type == 'INSURANCE':
        pp_val = confirmed_values.get('passport_number', '')
        HajiTravelInsurance.objects.update_or_create(
            source_document=doc,
            defaults={
                'haji': target_haji,
                'insurance_provider': confirmed_values.get('insurance_provider', ''),
                'policy_number': confirmed_values.get('policy_number', '').upper(),
                'policy_holder_name': confirmed_values.get('policy_holder_name', ''),
                'passport_number': pp_val.upper() if pp_val else '',
                'policy_type': confirmed_values.get('policy_type', ''),
                'policy_start_date': _parse_date_safe(confirmed_values.get('policy_start_date', '')),
                'policy_end_date': _parse_date_safe(confirmed_values.get('policy_end_date', '')),
                'coverage_amount': confirmed_values.get('coverage_amount', ''),
                'coverage_currency': confirmed_values.get('coverage_currency', '').upper(),
                'emergency_assistance_number': confirmed_values.get('emergency_assistance_number', ''),
                'insurance_issue_date': _parse_date_safe(confirmed_values.get('insurance_issue_date', '')),
                'insurance_status': confirmed_values.get('insurance_status', ''),
                'verification_status': review_status,
                'confirmed_by': user,
                'confirmed_at': now,
            },
        )

    elif effective_type == 'AGREEMENT':
        # Never overwrite Booking.agreement_amount or PaymentTransaction financial records automatically.
        # Optionally create a ModelAgreement catalog record only when absent and file is PDF.
        if doc.is_pdf:
            from agreements.models import ModelAgreement

            agr_no = confirmed_values.get('agreement_number', '').strip() or f'OCR-{doc.pk}'
            if not ModelAgreement.objects.filter(haji=target_haji, agreement_number=agr_no).exists():
                agr_date = _parse_date_safe(confirmed_values.get('agreement_date', '')) or timezone.localdate()
                desc_parts = []
                if confirmed_values.get('package_name'):
                    desc_parts.append(f"Package: {confirmed_values['package_name']}")
                if confirmed_values.get('package_amount'):
                    desc_parts.append(f"Extracted Package Amount: {confirmed_values['package_amount']}")
                if confirmed_values.get('terms_and_conditions'):
                    desc_parts.append(f"Terms: {confirmed_values['terms_and_conditions'][:400]}")
                agr = ModelAgreement.objects.create(
                    haji=target_haji,
                    haji_registration_number=target_haji.formatted_serial,
                    title=confirmed_values.get('package_name') or doc.display_title or 'Model Agreement',
                    agreement_number=agr_no[:80],
                    agreement_date=agr_date,
                    original_filename=doc.original_filename,
                    file_size=doc.file_size,
                    mime_type=doc.mime_type,
                    description='\n'.join(desc_parts),
                    status=ModelAgreement.STATUS_UPLOADED,
                    uploaded_by=user,
                    updated_by=user,
                )
                doc.file.open('rb')
                try:
                    agr.pdf_file.save(doc.original_filename, doc.file, save=True)
                finally:
                    doc.file.close()

    if updated_haji_fields:
        target_haji.updated_by = user
        target_haji.save()


def submitted_full_addr(orig_fields: dict, doc: HajiDocument) -> str:
    ext = doc.latest_extraction
    return (ext.full_extracted_address if ext else '') or orig_fields.get('full_extracted_address', '')
