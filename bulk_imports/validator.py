"""Row validation, in-file & tenant-DB duplicate detection, and Needs Review classification."""
import re
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Tuple

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone

from accounts.models import CompanySettings
from agents.models import Agent
from bookings.models import Booking
from hajis.forms import validate_pin_for_country
from hajis.models import Haji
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

from .models import BulkImportBatch, BulkImportRow
from .parser import parse_flexible_date


VALID_GENDERS = {
    'm': 'Male',
    'male': 'Male',
    'f': 'Female',
    'female': 'Female',
    'o': 'Other',
    'other': 'Other',
}

VALID_VERIFICATION = {
    'verified': Haji.VERIFY_YES,
    'done': Haji.VERIFY_YES,
    'yes': Haji.VERIFY_YES,
    'true': Haji.VERIFY_YES,
    'pending': Haji.VERIFY_PENDING,
    'no': Haji.VERIFY_NO,
    'not applicable': Haji.VERIFY_NO,
    'na': Haji.VERIFY_NO,
    'n/a': Haji.VERIFY_NO,
}

VALID_PAYMENT_MODES = {
    'cash': PaymentTransaction.MODE_CASH,
    'bank transfer': PaymentTransaction.MODE_BANK_TRANSFER,
    'bank': PaymentTransaction.MODE_BANK_TRANSFER,
    'neft': PaymentTransaction.MODE_BANK_TRANSFER,
    'rtgs': PaymentTransaction.MODE_BANK_TRANSFER,
    'imps': PaymentTransaction.MODE_BANK_TRANSFER,
    'upi': PaymentTransaction.MODE_UPI,
    'cheque': PaymentTransaction.MODE_CHEQUE,
    'check': PaymentTransaction.MODE_CHEQUE,
    'other': PaymentTransaction.MODE_OTHER,
}

ROOM_SHARING_ALIASES = {
    'single': 'Single',
    '1': 'Single',
    'double': '2 Sharing (Double)',
    '2': '2 Sharing (Double)',
    '2 sharing': '2 Sharing (Double)',
    '2 sharing (double)': '2 Sharing (Double)',
    'triple': '3 Sharing (Triple)',
    '3': '3 Sharing (Triple)',
    '3 sharing': '3 Sharing (Triple)',
    '3 sharing (triple)': '3 Sharing (Triple)',
    'quad': '4 Sharing (Quad)',
    '4': '4 Sharing (Quad)',
    '4 sharing': '4 Sharing (Quad)',
    '4 sharing (quad)': '4 Sharing (Quad)',
    'quint': '5 Sharing (Quint)',
    '5': '5 Sharing (Quint)',
    '5 sharing': '5 Sharing (Quint)',
    '5 sharing (quint)': '5 Sharing (Quint)',
    'family suite': 'Family Suite',
    'family': 'Family Suite',
    'custom': 'Custom / Sharing',
    'custom / sharing': 'Custom / Sharing',
}


def mask_aadhaar_val(val: str) -> str:
    digits = re.sub(r'\D', '', str(val or ''))
    if len(digits) == 12:
        return f'XXXXXXXX{digits[-4:]}'
    if len(digits) >= 4:
        return f'XXXX{digits[-4:]}'
    return ''


def mask_pan_val(val: str) -> str:
    s = re.sub(r'\s+', '', str(val or '')).upper()
    if len(s) == 10:
        return f'{s[:2]}XXXXX{s[-3:]}'
    return s


def mask_passport_val(val: str) -> str:
    s = re.sub(r'\s+', '', str(val or '')).upper()
    if len(s) >= 5:
        return f'{s[:2]}{"*" * (len(s) - 4)}{s[-2:]}'
    return s


def _parse_decimal(raw_val: str, field_label: str, allow_zero: bool = True):
    val = str(raw_val or '').strip()
    if not val:
        return None
    cleaned = re.sub(r'[₹$,\s]', '', val)
    try:
        dec = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        raise ValidationError(f'{field_label} must be a valid numeric amount (got "{val}").')
    if dec < 0 or (not allow_zero and dec <= 0):
        raise ValidationError(f'{field_label} must be greater than zero.' if not allow_zero else f'{field_label} cannot be negative.')
    return dec.quantize(Decimal('0.01'))


def _build_agent_lookup() -> Tuple[Dict[str, Agent], Dict[str, Agent], Dict[str, Agent]]:
    by_code = {}
    by_name = {}
    by_phone = {}
    for ag in Agent.objects.filter(is_active=True).order_by('id'):
        if ag.agent_id:
            by_code[ag.agent_id.strip().lower()] = ag
        if ag.name:
            by_name[ag.name.strip().lower()] = ag
        if ag.contact_number:
            digits = re.sub(r'\D', '', ag.contact_number)
            if len(digits) >= 10:
                by_phone[digits[-10:]] = ag
    return by_code, by_name, by_phone


def _build_package_lookup() -> Tuple[Dict[str, Package], Dict[str, Package]]:
    by_code = {}
    by_name = {}
    for pkg in Package.objects.filter(is_active=True).order_by('id'):
        if pkg.name:
            by_name[pkg.name.strip().lower()] = pkg
            # Also allow matching by normalized alphanumeric slug without spaces
            slug = re.sub(r'[^a-z0-9]', '', pkg.name.lower())
            if slug:
                by_code[slug] = pkg
    return by_code, by_name


def _match_agent(agent_raw: str, agent_phone_raw: str, batch: BulkImportBatch, lookups):
    by_code, by_name, by_phone = lookups
    overrides = batch.agent_overrides_json or {}
    key_raw = (agent_raw or '').strip()

    # Manual override first (keyed by raw string OR '__default_missing__')
    override_id = overrides.get(key_raw) or (overrides.get('__blank__') if not key_raw else None)
    if override_id:
        ag = Agent.objects.filter(pk=override_id, is_active=True).first()
        if ag:
            return ag, True

    if key_raw:
        low = key_raw.lower()
        if low in by_code:
            return by_code[low], False
        if low in by_name:
            return by_name[low], False

    if agent_phone_raw:
        digits = re.sub(r'\D', '', agent_phone_raw)
        if len(digits) >= 10 and digits[-10:] in by_phone:
            return by_phone[digits[-10:]], False

    if not key_raw and batch.default_agent_id:
        ag = Agent.objects.filter(pk=batch.default_agent_id, is_active=True).first()
        if ag:
            return ag, False

    return None, False


def _match_package(pkg_raw: str, batch: BulkImportBatch, lookups):
    by_slug, by_name = lookups
    overrides = batch.package_overrides_json or {}
    key_raw = (pkg_raw or '').strip()
    if not key_raw:
        override_id = overrides.get('__blank__')
        if override_id:
            pkg = Package.objects.filter(pk=override_id, is_active=True).first()
            return pkg, True
        if batch.default_package_id:
            pkg = Package.objects.filter(pk=batch.default_package_id, is_active=True).first()
            if pkg:
                return pkg, False
        return None, False

    override_id = overrides.get(key_raw)
    if override_id:
        pkg = Package.objects.filter(pk=override_id, is_active=True).first()
        if pkg:
            return pkg, True

    low = key_raw.lower()
    if low in by_name:
        return by_name[low], False
    slug = re.sub(r'[^a-z0-9]', '', low)
    if slug and slug in by_slug:
        return by_slug[slug], False
    return None, False


def revalidate_batch(batch: BulkImportBatch) -> BulkImportBatch:
    """
    Validate all rows in `batch` against business rules, mandatory fields,
    in-file uniqueness, and current tenant DB uniqueness.
    """
    settings_obj = CompanySettings.get_solo()
    default_country = settings_obj.default_country or 'India'
    today = timezone.localdate()

    mapping = batch.column_mapping_json or {}
    reverse_map: Dict[str, str] = {}
    for excel_col, crm_field in mapping.items():
        if crm_field and crm_field not in reverse_map:
            reverse_map[crm_field] = excel_col

    def extract(raw_dict: dict, field_key: str) -> str:
        col = reverse_map.get(field_key)
        if col:
            return str(raw_dict.get(col, '') or '').strip()
        return ''

    # Current tenant DB lookup sets (NEVER checks other tenants!)
    existing_contacts = set(
        Haji.objects.filter(is_deleted=False)
        .exclude(normalized_contact='')
        .values_list('normalized_contact', flat=True)
    )
    existing_passports = set(
        Haji.objects.filter(is_deleted=False)
        .exclude(passport_hash='')
        .values_list('passport_hash', flat=True)
    )
    existing_pans = set(
        Haji.objects.filter(is_deleted=False)
        .exclude(pan_hash='')
        .values_list('pan_hash', flat=True)
    )
    existing_aadhaars = set(
        Haji.objects.filter(is_deleted=False)
        .exclude(aadhaar_hash='')
        .values_list('aadhaar_hash', flat=True)
    )

    seen_contacts: Dict[str, int] = {}
    seen_passports: Dict[str, int] = {}
    seen_pans: Dict[str, int] = {}
    seen_aadhaars: Dict[str, int] = {}

    agent_lookups = _build_agent_lookup()
    package_lookups = _build_package_lookup()

    rows = list(batch.rows.order_by('row_number', 'id'))
    counts = {
        BulkImportRow.CAT_READY: 0,
        BulkImportRow.CAT_DUPLICATE: 0,
        BulkImportRow.CAT_ERROR: 0,
        BulkImportRow.CAT_NEEDS_REVIEW: 0,
    }

    for row_obj in rows:
        raw = row_obj.raw_json or {}
        errors: List[str] = []
        warnings: List[str] = []
        is_duplicate = False
        needs_review = False

        # Skip touching already-imported rows in case batch re-validates on retry
        if row_obj.execution_status == BulkImportRow.EXEC_IMPORTED and row_obj.created_haji_id:
            row_obj.category = BulkImportRow.CAT_READY
            counts[BulkImportRow.CAT_READY] += 1
            continue

        # 1. Personal Details
        full_name = extract(raw, 'full_name')
        surname = extract(raw, 'surname')
        given_name = extract(raw, 'given_name')
        if not full_name and given_name:
            full_name = f'{given_name} {surname}'.strip()
        if not full_name:
            errors.append('Full Name is required.')
        elif len(full_name) < 2:
            errors.append('Full Name must be at least 2 characters.')

        country = extract(raw, 'address_country') or default_country
        nationality = extract(raw, 'nationality') or ('Indian' if country.lower() in ('india', 'in') else '')

        raw_gender = extract(raw, 'gender').lower()
        gender = ''
        if raw_gender:
            if raw_gender in VALID_GENDERS:
                gender = VALID_GENDERS[raw_gender]
            else:
                errors.append(f'Invalid gender "{extract(raw, "gender")}" (use Male, Female, or Other).')

        dob_raw = extract(raw, 'dob')
        dob = None
        if dob_raw:
            dob = parse_flexible_date(dob_raw)
            if not dob:
                errors.append(f'Invalid Date of Birth "{dob_raw}" (use YYYY-MM-DD or DD-MM-YYYY).')
            elif dob > today:
                errors.append('Date of Birth cannot be in the future.')

        alt_phone_raw = extract(raw, 'alternate_number')
        alt_phone = ''
        if alt_phone_raw:
            try:
                alt_phone = normalize_phone_number(alt_phone_raw, default_country=country)
            except ValidationError as exc:
                errors.append(f'Alternate Mobile: {exc.message}')

        email_raw = extract(raw, 'email')
        clean_email = ''
        if email_raw:
            try:
                validate_email(email_raw)
                clean_email = email_raw.lower()
            except ValidationError:
                errors.append(f'Invalid email address "{email_raw}".')

        # 2. Mandatory Contact Number & Duplicate Check
        contact_raw = extract(raw, 'contact_number')
        norm_contact = ''
        if not contact_raw:
            errors.append('Contact Number (Mobile) is required.')
        else:
            try:
                norm_contact = normalize_phone_number(contact_raw, default_country=country)
            except ValidationError as exc:
                errors.append(exc.message)

        if norm_contact:
            if norm_contact in existing_contacts:
                is_duplicate = True
                errors.append(DUPLICATE_CONTACT_MSG)
            elif norm_contact in seen_contacts:
                is_duplicate = True
                errors.append(f'Duplicate mobile number found in uploaded file (first seen on Row {seen_contacts[norm_contact]}).')
            else:
                seen_contacts[norm_contact] = row_obj.row_number

        # 3. Mandatory Passport Number, Dates & Duplicate Check
        passport_raw = extract(raw, 'passport_number')
        norm_passport = ''
        passport_hash = ''
        if not passport_raw:
            errors.append('Passport Number is required.')
        else:
            try:
                norm_passport = normalize_passport(passport_raw, country=country)
                passport_hash = compute_sensitive_hash(norm_passport)
            except ValidationError as exc:
                errors.append(exc.message)

        if passport_hash:
            if passport_hash in existing_passports:
                is_duplicate = True
                errors.append(DUPLICATE_PASSPORT_MSG)
            elif passport_hash in seen_passports:
                is_duplicate = True
                errors.append(f'Duplicate Passport number found in uploaded file (first seen on Row {seen_passports[passport_hash]}).')
            else:
                seen_passports[passport_hash] = row_obj.row_number

        p_issue = parse_flexible_date(extract(raw, 'passport_issue_date'))
        if extract(raw, 'passport_issue_date') and not p_issue:
            errors.append('Invalid Passport Issue Date format.')
        p_expiry = parse_flexible_date(extract(raw, 'passport_expiry_date'))
        if extract(raw, 'passport_expiry_date') and not p_expiry:
            errors.append('Invalid Passport Expiry Date format.')
        elif p_expiry and p_issue and p_expiry <= p_issue:
            errors.append('Passport Expiry Date must be later than Issue Date.')
        elif p_expiry and p_expiry < today:
            warnings.append('Passport expiry date is already in the past.')
            needs_review = True

        # 4. Optional PAN Number & Duplicate Check (when provided)
        pan_raw = extract(raw, 'pan_number')
        norm_pan = ''
        pan_hash = ''
        if pan_raw:
            try:
                norm_pan = normalize_pan(pan_raw)
                pan_hash = compute_sensitive_hash(norm_pan)
            except ValidationError as exc:
                errors.append(exc.message)

        if pan_hash:
            if pan_hash in existing_pans:
                is_duplicate = True
                errors.append(DUPLICATE_PAN_MSG)
            elif pan_hash in seen_pans:
                is_duplicate = True
                errors.append(f'Duplicate PAN number found in uploaded file (first seen on Row {seen_pans[pan_hash]}).')
            else:
                seen_pans[pan_hash] = row_obj.row_number

        pan_dob = parse_flexible_date(extract(raw, 'pan_dob'))
        if extract(raw, 'pan_dob') and not pan_dob:
            errors.append('Invalid PAN Date of Birth format.')

        # 5. Optional Aadhaar Number & Duplicate Check (when provided)
        aadhaar_raw = extract(raw, 'aadhaar_number')
        norm_aadhaar = ''
        aadhaar_hash = ''
        if aadhaar_raw:
            try:
                norm_aadhaar = normalize_aadhaar(aadhaar_raw)
                aadhaar_hash = compute_sensitive_hash(norm_aadhaar)
            except ValidationError as exc:
                errors.append(exc.message)

        if aadhaar_hash:
            if aadhaar_hash in existing_aadhaars:
                is_duplicate = True
                errors.append(DUPLICATE_AADHAAR_MSG)
            elif aadhaar_hash in seen_aadhaars:
                is_duplicate = True
                errors.append(f'Duplicate Aadhaar number found in uploaded file (first seen on Row {seen_aadhaars[aadhaar_hash]}).')
            else:
                seen_aadhaars[aadhaar_hash] = row_obj.row_number

        aadhaar_dob_raw = extract(raw, 'aadhaar_dob')
        aadhaar_dob = parse_flexible_date(aadhaar_dob_raw)
        aadhaar_yob = ''
        if aadhaar_dob:
            aadhaar_yob = str(aadhaar_dob.year)
        elif re.match(r'^(19|20)\d{2}$', aadhaar_dob_raw):
            aadhaar_yob = aadhaar_dob_raw

        # 6. Structured Address Validation
        pin_raw = extract(raw, 'address_pin_code')
        clean_pin = ''
        if pin_raw:
            try:
                clean_pin = validate_pin_for_country(pin_raw, country)
            except ValidationError as exc:
                errors.append(exc.message)

        # 7. Optional Agent & Mandatory Package Validation
        agent_raw = extract(raw, 'agent')
        agent_phone_raw = extract(raw, 'agent_contact')
        agent_obj, _ = _match_agent(agent_raw, agent_phone_raw, batch, agent_lookups)
        if not agent_obj and agent_raw:
            needs_review = True
            warnings.append(f'Agent "{agent_raw}" does not match any active Agent in CRM. Map or confirm an active Agent, or clear to leave unassigned.')

        pkg_raw = extract(raw, 'package_name')
        pkg_obj, pkg_overridden = _match_package(pkg_raw, batch, package_lookups)
        if not pkg_obj:
            if not pkg_raw:
                errors.append('Package is required to register a Booking. Select a Default Package or map a Package column.')
            elif not pkg_overridden:
                needs_review = True
                warnings.append(f'Package "{pkg_raw}" does not match any active CRM Package. Select a Package override (never auto-created).')

        # 8. Financials & Payment Validation
        agreement_raw = extract(raw, 'agreement_amount')
        agreement_dec = None
        if agreement_raw:
            try:
                agreement_dec = _parse_decimal(agreement_raw, 'Agreement Amount', allow_zero=True)
            except ValidationError as exc:
                errors.append(exc.message)
        elif pkg_obj:
            agreement_dec = pkg_obj.standard_rate
        elif not agreement_raw:
            agreement_dec = Decimal('0.00')

        advance_raw = extract(raw, 'advance_amount')
        advance_dec = Decimal('0.00')
        if advance_raw:
            try:
                advance_dec = _parse_decimal(advance_raw, 'Advance Amount', allow_zero=True) or Decimal('0.00')
            except ValidationError as exc:
                errors.append(exc.message)
        if advance_dec > 0 and agreement_dec is not None and agreement_dec > 0 and advance_dec > agreement_dec:
            errors.append('Advance / Initial Payment cannot exceed Agreement Amount.')

        pay_mode_raw = extract(raw, 'payment_mode').lower()
        pay_mode = VALID_PAYMENT_MODES.get(pay_mode_raw, PaymentTransaction.MODE_CASH) if pay_mode_raw else PaymentTransaction.MODE_CASH
        pay_date = parse_flexible_date(extract(raw, 'payment_date'))
        if extract(raw, 'payment_date') and not pay_date:
            errors.append('Invalid Payment Date format.')

        room_raw = extract(raw, 'room_sharing_type').lower()
        room_sharing = ROOM_SHARING_ALIASES.get(room_raw, '4 Sharing (Quad)') if room_raw else '4 Sharing (Quad)'

        # 9. Travel Dates
        dep_date = parse_flexible_date(extract(raw, 'tentative_departure_date'))
        if extract(raw, 'tentative_departure_date') and not dep_date:
            errors.append('Invalid Tentative Departure Date format.')
        arr_date = parse_flexible_date(extract(raw, 'tentative_arrival_date'))
        if extract(raw, 'tentative_arrival_date') and not arr_date:
            errors.append('Invalid Tentative Arrival Date format.')
        if dep_date and arr_date and arr_date < dep_date:
            errors.append('Tentative Arrival Date cannot be earlier than Departure Date.')

        # Verification status hints
        pan_status_raw = extract(raw, 'pan_verification_status')
        pan_linked = VALID_VERIFICATION.get(pan_status_raw.lower(), Haji.VERIFY_PENDING)
        aadhaar_status_raw = extract(raw, 'aadhaar_verification_status')
        aadhaar_linked = VALID_VERIFICATION.get(aadhaar_status_raw.lower(), Haji.VERIFY_PENDING)

        # Classification priority: DUPLICATE > ERROR > NEEDS_REVIEW > READY
        if is_duplicate:
            category = BulkImportRow.CAT_DUPLICATE
        elif errors:
            category = BulkImportRow.CAT_ERROR
        elif needs_review:
            category = BulkImportRow.CAT_NEEDS_REVIEW
        else:
            category = BulkImportRow.CAT_READY

        counts[category] += 1

        normalized_payload = {
            'full_name': full_name,
            'surname': surname,
            'given_name': given_name,
            'gender': gender,
            'date_of_birth': dob.isoformat() if dob else '',
            'place_of_birth': extract(raw, 'place_of_birth'),
            'father_name': extract(raw, 'father_husband_name'),
            'mother_name': extract(raw, 'mother_name'),
            'nationality': nationality,
            'contact_number': norm_contact,
            'emergency_contact_number': alt_phone,
            'email': clean_email,
            'house_number': extract(raw, 'address_house_no'),
            'floor_number': extract(raw, 'address_floor_no'),
            'street_building': extract(raw, 'address_street_building'),
            'area_locality': extract(raw, 'address_area_locality'),
            'city': extract(raw, 'address_city'),
            'district': extract(raw, 'address_district'),
            'state': extract(raw, 'address_state'),
            'pin_code': clean_pin,
            'country': country,
            'full_address': extract(raw, 'address'),
            'passport_number': norm_passport,
            'passport_holder_name': extract(raw, 'passport_holder_name'),
            'passport_type': extract(raw, 'passport_type'),
            'passport_issuing_authority': extract(raw, 'passport_issuing_authority'),
            'passport_issue_date': p_issue.isoformat() if p_issue else '',
            'passport_issue_place': extract(raw, 'passport_issue_place'),
            'passport_expiry_date': p_expiry.isoformat() if p_expiry else '',
            'passport_front_ref': extract(raw, 'passport_front_ref'),
            'passport_back_ref': extract(raw, 'passport_back_ref'),
            'pan_number': norm_pan,
            'pan_holder_name': extract(raw, 'pan_holder_name'),
            'pan_father_name': extract(raw, 'pan_father_name'),
            'pan_dob': pan_dob.isoformat() if pan_dob else '',
            'pan_verification_status': pan_status_raw,
            'pan_linked_status': pan_linked,
            'pan_doc_ref': extract(raw, 'pan_doc_ref'),
            'aadhaar_number': norm_aadhaar,
            'aadhaar_holder_name': extract(raw, 'aadhaar_holder_name'),
            'aadhaar_dob': aadhaar_dob.isoformat() if aadhaar_dob else '',
            'aadhaar_year_of_birth': aadhaar_yob,
            'aadhaar_gender': VALID_GENDERS.get(extract(raw, 'aadhaar_gender').lower(), extract(raw, 'aadhaar_gender')),
            'aadhaar_address': extract(raw, 'aadhaar_address'),
            'aadhaar_verification_status': aadhaar_status_raw,
            'aadhaar_linked_status': aadhaar_linked,
            'aadhaar_doc_front_ref': extract(raw, 'aadhaar_doc_front_ref'),
            'aadhaar_doc_back_ref': extract(raw, 'aadhaar_doc_back_ref'),
            'agent_id': agent_obj.pk if agent_obj else None,
            'package_id': pkg_obj.pk if pkg_obj else None,
            'agreement_amount': str(agreement_dec if agreement_dec is not None else Decimal('0.00')),
            'room_sharing': room_sharing,
            'package_notes': extract(raw, 'package_notes'),
            'departure_place': extract(raw, 'departure_place'),
            'arrival_place': extract(raw, 'arrival_place'),
            'tentative_departure_date': dep_date.isoformat() if dep_date else '',
            'tentative_arrival_date': arr_date.isoformat() if arr_date else '',
            'flight_number': extract(raw, 'flight_number'),
            'airline': extract(raw, 'airline'),
            'advance_amount': str(advance_dec),
            'payment_mode': pay_mode,
            'payment_reference_no': extract(raw, 'payment_reference_no'),
            'payment_date': pay_date.isoformat() if pay_date else '',
            'payment_remarks': extract(raw, 'payment_remarks'),
            'notes': extract(raw, 'notes'),
        }

        preview_masked = {
            'gender': gender or '-',
            'dob': dob.isoformat() if dob else '-',
            'father_name': normalized_payload['father_name'] or '-',
            'city_state': ', '.join(x for x in [normalized_payload['city'], normalized_payload['state'], normalized_payload['pin_code']] if x) or '-',
            'passport_masked': mask_passport_val(norm_passport),
            'passport_holder_name': normalized_payload['passport_holder_name'] or '-',
            'passport_expiry': normalized_payload['passport_expiry_date'] or '-',
            'pan_masked': mask_pan_val(norm_pan),
            'pan_holder_name': normalized_payload['pan_holder_name'] or '-',
            'aadhaar_masked': mask_aadhaar_val(norm_aadhaar),
            'aadhaar_holder_name': normalized_payload['aadhaar_holder_name'] or '-',
            'departure': f"{normalized_payload['departure_place'] or '-'} -> {normalized_payload['arrival_place'] or '-'}",
            'travel_dates': f"{normalized_payload['tentative_departure_date'] or '-'} to {normalized_payload['tentative_arrival_date'] or '-'}",
            'advance_amount': str(advance_dec) if advance_dec > 0 else '-',
        }

        row_obj.category = category
        row_obj.full_name = full_name[:200]
        row_obj.contact_number = (norm_contact or contact_raw)[:25]
        row_obj.passport_masked = mask_passport_val(norm_passport or passport_raw)[:40]
        row_obj.pan_masked = mask_pan_val(norm_pan or pan_raw)[:30]
        row_obj.aadhaar_masked = mask_aadhaar_val(norm_aadhaar or aadhaar_raw)[:30]
        row_obj.package_name = (pkg_obj.name if pkg_obj else pkg_raw)[:200]
        row_obj.agent_label = (f'{agent_obj.agent_id} — {agent_obj.name}' if agent_obj else agent_raw)[:200]
        row_obj.agreement_amount = str(agreement_dec if agreement_dec is not None else agreement_raw)[:50]
        row_obj.resolved_agent = agent_obj
        row_obj.resolved_package = pkg_obj
        row_obj.errors_json = errors
        row_obj.warnings_json = warnings
        row_obj.preview_masked_json = preview_masked
        row_obj.set_normalized_payload(normalized_payload)

    BulkImportRow.objects.bulk_update(
        rows,
        [
            'category', 'full_name', 'contact_number', 'passport_masked', 'pan_masked', 'aadhaar_masked',
            'package_name', 'agent_label', 'agreement_amount', 'resolved_agent', 'resolved_package',
            'errors_json', 'warnings_json', 'preview_masked_json', 'encrypted_normalized_json',
        ],
        batch_size=200,
    )

    batch.total_rows = len(rows)
    batch.ready_count = counts[BulkImportRow.CAT_READY]
    batch.duplicate_count = counts[BulkImportRow.CAT_DUPLICATE]
    batch.error_count = counts[BulkImportRow.CAT_ERROR]
    batch.needs_review_count = counts[BulkImportRow.CAT_NEEDS_REVIEW]
    batch.status = BulkImportBatch.STATUS_VALIDATED
    batch.save(
        update_fields=[
            'total_rows', 'ready_count', 'duplicate_count', 'error_count', 'needs_review_count', 'status', 'updated_at'
        ]
    )
    return batch
