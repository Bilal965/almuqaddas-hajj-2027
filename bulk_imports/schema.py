import re
from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class ImportFieldDef:
    key: str
    label: str
    section: str
    required: bool = False
    aliases: tuple = ()
    help_text: str = ''


IMPORT_FIELD_DEFS: List[ImportFieldDef] = [
    # 1. Haji Personal Details
    ImportFieldDef(
        key='full_name',
        label='Full Name',
        section='Haji Personal Details',
        required=True,
        aliases=(
            'name', 'full name', 'haji name', 'pilgrim name', 'full_name', 'haji full name',
            'applicant name', 'passenger name', 'pax name', 'given name & surname',
        ),
    ),
    ImportFieldDef(
        key='surname',
        label='Surname / Last Name',
        section='Haji Personal Details',
        aliases=('surname', 'last name', 'family name', 'last_name'),
    ),
    ImportFieldDef(
        key='given_name',
        label='Given Name / First Name',
        section='Haji Personal Details',
        aliases=('given name', 'first name', 'given_name', 'first_name'),
    ),
    ImportFieldDef(
        key='gender',
        label='Gender',
        section='Haji Personal Details',
        aliases=('gender', 'sex'),
    ),
    ImportFieldDef(
        key='dob',
        label='Date of Birth',
        section='Haji Personal Details',
        aliases=('dob', 'date of birth', 'birth date', 'd.o.b', 'date_of_birth', 'birthdate'),
    ),
    ImportFieldDef(
        key='place_of_birth',
        label='Place of Birth',
        section='Haji Personal Details',
        aliases=('place of birth', 'birth place', 'pob', 'place_of_birth'),
    ),
    ImportFieldDef(
        key='father_husband_name',
        label='Father / Husband Name',
        section='Haji Personal Details',
        aliases=('father name', 'father / husband name', 'father/husband name', 'guardian name', 'husband name', 'father_husband_name'),
    ),
    ImportFieldDef(
        key='mother_name',
        label='Mother Name',
        section='Haji Personal Details',
        aliases=('mother name', 'mother_name', "mother's name"),
    ),
    ImportFieldDef(
        key='nationality',
        label='Nationality',
        section='Haji Personal Details',
        aliases=('nationality', 'citizenship'),
    ),
    ImportFieldDef(
        key='contact_number',
        label='Contact Number (Mobile)',
        section='Haji Personal Details',
        required=True,
        aliases=(
            'mobile', 'phone', 'contact', 'mobile number', 'contact number', 'phone number',
            'contact_number', 'haji mobile', 'pilgrim mobile', 'whatsapp', 'cell',
        ),
    ),
    ImportFieldDef(
        key='alternate_number',
        label='Alternate Mobile',
        section='Haji Personal Details',
        aliases=('alternate mobile', 'alternate number', 'alt mobile', 'secondary phone', 'alternate_number', 'alt phone'),
    ),
    ImportFieldDef(
        key='email',
        label='Email Address',
        section='Haji Personal Details',
        aliases=('email', 'email id', 'email address', 'e-mail'),
    ),
    ImportFieldDef(
        key='notes',
        label='General Notes / Remarks',
        section='Haji Personal Details',
        aliases=('notes', 'remarks', 'general remarks', 'comments'),
    ),

    # 2. Structured Address Details
    ImportFieldDef(
        key='address_house_no',
        label='House Number / House Name',
        section='Structured Address',
        aliases=('house no', 'house number', 'house no / name', 'flat no', 'address_house_no', 'house / flat no'),
    ),
    ImportFieldDef(
        key='address_floor_no',
        label='Floor Number',
        section='Structured Address',
        aliases=('floor', 'floor no', 'floor number', 'address_floor_no'),
    ),
    ImportFieldDef(
        key='address_street_building',
        label='Street / Building Name',
        section='Structured Address',
        aliases=('street', 'building', 'street / building', 'street / building name', 'apartment', 'address_street_building'),
    ),
    ImportFieldDef(
        key='address_area_locality',
        label='Area / Locality / Sector',
        section='Structured Address',
        aliases=('area', 'locality', 'area / locality', 'sector', 'mohalla', 'colony', 'address_area_locality'),
    ),
    ImportFieldDef(
        key='address_city',
        label='City / Town / Village',
        section='Structured Address',
        aliases=('city', 'town', 'village', 'city / town', 'address_city'),
    ),
    ImportFieldDef(
        key='address_district',
        label='District',
        section='Structured Address',
        aliases=('district', 'address_district'),
    ),
    ImportFieldDef(
        key='address_state',
        label='State',
        section='Structured Address',
        aliases=('state', 'province', 'address_state'),
    ),
    ImportFieldDef(
        key='address_pin_code',
        label='PIN / Postal Code',
        section='Structured Address',
        aliases=('pin', 'pin code', 'pincode', 'postal code', 'zip', 'zip code', 'address_pin_code'),
    ),
    ImportFieldDef(
        key='address_country',
        label='Country',
        section='Structured Address',
        aliases=('country', 'address_country'),
    ),
    ImportFieldDef(
        key='address',
        label='Full Address (Single Block)',
        section='Structured Address',
        aliases=('address', 'full address', 'residential address', 'permanent address', 'complete address'),
    ),

    # 3. Passport Details
    ImportFieldDef(
        key='passport_number',
        label='Passport Number',
        section='Passport Details',
        required=True,
        aliases=('passport', 'passport no', 'passport number', 'passport_number', 'pp no'),
    ),
    ImportFieldDef(
        key='passport_holder_name',
        label='Passport Holder Name',
        section='Passport Details',
        aliases=('passport holder name', 'name as per passport', 'passport name', 'passport_holder_name'),
    ),
    ImportFieldDef(
        key='passport_type',
        label='Passport Type',
        section='Passport Details',
        aliases=('passport type', 'passport_type'),
    ),
    ImportFieldDef(
        key='passport_issuing_authority',
        label='Passport Issuing Authority',
        section='Passport Details',
        aliases=('passport issuing authority', 'issuing authority', 'passport_issuing_authority'),
    ),
    ImportFieldDef(
        key='passport_issue_date',
        label='Passport Date of Issue',
        section='Passport Details',
        aliases=('passport issue date', 'issue date', 'date of issue', 'passport_issue_date'),
    ),
    ImportFieldDef(
        key='passport_issue_place',
        label='Passport Place of Issue',
        section='Passport Details',
        aliases=('passport issue place', 'place of issue', 'issue place', 'passport_issue_place'),
    ),
    ImportFieldDef(
        key='passport_expiry_date',
        label='Passport Date of Expiry',
        section='Passport Details',
        aliases=('passport expiry', 'passport expiry date', 'expiry date', 'date of expiry', 'passport_expiry_date'),
    ),
    ImportFieldDef(
        key='passport_front_ref',
        label='Passport Front Document Reference',
        section='Passport Details',
        aliases=('passport front doc', 'passport front file', 'passport front reference', 'passport_front_ref', 'passport front document'),
    ),
    ImportFieldDef(
        key='passport_back_ref',
        label='Passport Back Document Reference',
        section='Passport Details',
        aliases=('passport back doc', 'passport back file', 'passport back reference', 'passport_back_ref', 'passport back document'),
    ),

    # 4. PAN Details
    ImportFieldDef(
        key='pan_number',
        label='PAN Number',
        section='PAN Details',
        required=False,
        aliases=('pan', 'pan no', 'pan number', 'pan_number', 'pan card', 'pan card no'),
    ),
    ImportFieldDef(
        key='pan_holder_name',
        label='Name as per PAN Card',
        section='PAN Details',
        aliases=('pan name', 'name as per pan', 'pan holder name', 'pan_holder_name'),
    ),
    ImportFieldDef(
        key='pan_father_name',
        label="Father's Name (on PAN)",
        section='PAN Details',
        aliases=('pan father name', "father's name on pan", 'pan_father_name'),
    ),
    ImportFieldDef(
        key='pan_dob',
        label='Date of Birth (on PAN)',
        section='PAN Details',
        aliases=('pan dob', 'dob on pan', 'pan_dob'),
    ),
    ImportFieldDef(
        key='pan_verification_status',
        label='PAN Verification Status',
        section='PAN Details',
        aliases=('pan verification status', 'pan status', 'pan_verification_status'),
    ),
    ImportFieldDef(
        key='pan_doc_ref',
        label='PAN Document Reference',
        section='PAN Details',
        aliases=('pan doc', 'pan document', 'pan file', 'pan_doc_ref', 'pan file reference'),
    ),

    # 5. Aadhaar Details
    ImportFieldDef(
        key='aadhaar_number',
        label='Aadhaar Number',
        section='Aadhaar Details',
        required=False,
        aliases=('aadhaar', 'aadhar', 'uid', 'aadhaar no', 'aadhaar number', 'aadhar no', 'aadhar number', 'aadhaar_number'),
    ),
    ImportFieldDef(
        key='aadhaar_holder_name',
        label='Name as per Aadhaar',
        section='Aadhaar Details',
        aliases=('aadhaar name', 'aadhar name', 'name as per aadhaar', 'aadhaar holder name', 'aadhaar_holder_name'),
    ),
    ImportFieldDef(
        key='aadhaar_dob',
        label='DOB / YOB (on Aadhaar)',
        section='Aadhaar Details',
        aliases=('aadhaar dob', 'aadhar dob', 'aadhaar yob', 'aadhaar year of birth', 'aadhaar_dob'),
    ),
    ImportFieldDef(
        key='aadhaar_gender',
        label='Gender (on Aadhaar)',
        section='Aadhaar Details',
        aliases=('aadhaar gender', 'aadhar gender', 'aadhaar_gender'),
    ),
    ImportFieldDef(
        key='aadhaar_address',
        label='Address as per Aadhaar',
        section='Aadhaar Details',
        aliases=('aadhaar address', 'aadhar address', 'address as per aadhaar', 'aadhaar_address'),
    ),
    ImportFieldDef(
        key='aadhaar_verification_status',
        label='Aadhaar Verification Status',
        section='Aadhaar Details',
        aliases=('aadhaar verification status', 'aadhaar status', 'aadhaar_verification_status'),
    ),
    ImportFieldDef(
        key='aadhaar_doc_front_ref',
        label='Aadhaar Front Document Reference',
        section='Aadhaar Details',
        aliases=('aadhaar front doc', 'aadhaar front file', 'aadhaar front reference', 'aadhaar_doc_front_ref'),
    ),
    ImportFieldDef(
        key='aadhaar_doc_back_ref',
        label='Aadhaar Back Document Reference',
        section='Aadhaar Details',
        aliases=('aadhaar back doc', 'aadhaar back file', 'aadhaar back reference', 'aadhaar_doc_back_ref'),
    ),

    # 6. Agent & Package Details
    ImportFieldDef(
        key='agent',
        label='Assigned Agent (Name / Code)',
        section='Agent & Package Details',
        required=False,
        aliases=('agent', 'assigned agent', 'agent name', 'agent code', 'agent_code', 'broker', 'agent id'),
    ),
    ImportFieldDef(
        key='agent_contact',
        label='Agent Contact Number',
        section='Agent & Package Details',
        aliases=('agent contact', 'agent mobile', 'agent phone', 'agent_contact', 'agent contact number'),
    ),
    ImportFieldDef(
        key='package_name',
        label='Package Name / Code',
        section='Agent & Package Details',
        aliases=('package', 'package name', 'package code', 'package_name', 'package type'),
    ),
    ImportFieldDef(
        key='agreement_amount',
        label='Agreement Amount',
        section='Agent & Package Details',
        aliases=('agreement amount', 'total amount', 'package amount', 'agreed amount', 'agreement_amount', 'amount'),
    ),
    ImportFieldDef(
        key='room_sharing_type',
        label='Room Sharing Type',
        section='Agent & Package Details',
        aliases=('room sharing', 'room sharing type', 'room type', 'sharing', 'room_sharing_type'),
    ),
    ImportFieldDef(
        key='package_notes',
        label='Package Notes',
        section='Agent & Package Details',
        aliases=('package notes', 'booking notes', 'package_notes'),
    ),

    # 7. Travel Details
    ImportFieldDef(
        key='departure_place',
        label='Departure Place / Airport',
        section='Travel Details',
        aliases=('departure', 'departure place', 'departure city', 'departure_place', 'from city'),
    ),
    ImportFieldDef(
        key='arrival_place',
        label='Arrival Place / Destination',
        section='Travel Details',
        aliases=('arrival', 'arrival place', 'arrival city', 'arrival_place', 'destination'),
    ),
    ImportFieldDef(
        key='tentative_departure_date',
        label='Tentative Departure Date',
        section='Travel Details',
        aliases=('departure date', 'tentative departure date', 'travel date', 'tentative_departure_date', 'dep date'),
    ),
    ImportFieldDef(
        key='tentative_arrival_date',
        label='Tentative Arrival Date',
        section='Travel Details',
        aliases=('arrival date', 'tentative arrival date', 'return date', 'tentative_arrival_date', 'arr date'),
    ),
    ImportFieldDef(
        key='flight_number',
        label='Flight Number',
        section='Travel Details',
        aliases=('flight', 'flight no', 'flight number', 'flight_number'),
    ),
    ImportFieldDef(
        key='airline',
        label='Airline',
        section='Travel Details',
        aliases=('airline', 'airlines', 'carrier'),
    ),

    # 8. Payment Details (Optional Initial Payment)
    ImportFieldDef(
        key='advance_amount',
        label='Advance / Initial Payment Amount',
        section='Payment Details',
        aliases=('advance', 'advance amount', 'initial payment', 'paid amount', 'booking advance', 'advance_amount'),
    ),
    ImportFieldDef(
        key='payment_mode',
        label='Payment Mode',
        section='Payment Details',
        aliases=('payment mode', 'mode of payment', 'payment method', 'payment_mode'),
    ),
    ImportFieldDef(
        key='payment_reference_no',
        label='Payment Reference / UTR No',
        section='Payment Details',
        aliases=('payment reference', 'reference no', 'utr', 'transaction id', 'payment_reference_no', 'ref no'),
    ),
    ImportFieldDef(
        key='payment_date',
        label='Payment Date',
        section='Payment Details',
        aliases=('payment date', 'transaction date', 'paid date', 'payment_date'),
    ),
    ImportFieldDef(
        key='payment_remarks',
        label='Payment Remarks',
        section='Payment Details',
        aliases=('payment remarks', 'payment notes', 'payment_remarks'),
    ),
]

FIELD_DEF_MAP: Dict[str, ImportFieldDef] = {f.key: f for f in IMPORT_FIELD_DEFS}
MANDATORY_FIELDS = [f.key for f in IMPORT_FIELD_DEFS if f.required]


def _norm_header(raw: str) -> str:
    txt = str(raw or '').strip().lower()
    txt = txt.replace('_', ' ').replace('-', ' ')
    txt = re.sub(r'\*+', '', txt)
    txt = re.sub(r'\s*\([^)]*\)', '', txt)
    txt = re.sub(r'\s+', ' ', txt).strip()
    return txt


_ALIAS_TO_FIELD: Dict[str, str] = {}
for _fdef in IMPORT_FIELD_DEFS:
    _ALIAS_TO_FIELD[_norm_header(_fdef.key)] = _fdef.key
    _ALIAS_TO_FIELD[_norm_header(_fdef.label)] = _fdef.key
    for _alias in _fdef.aliases:
        _ALIAS_TO_FIELD[_norm_header(_alias)] = _fdef.key


def auto_map_headers(headers: List[str]) -> Dict[str, str]:
    """
    Exact alias-based header detection (never fuzzy-matches unrelated columns
    only because of partial word similarity).
    Returns {original_header: crm_field_key_or_empty}.
    """
    mapping: Dict[str, str] = {}
    used_targets = set()
    for header in headers:
        norm = _norm_header(header)
        target = _ALIAS_TO_FIELD.get(norm, '')
        if target and target not in used_targets:
            mapping[header] = target
            used_targets.add(target)
        else:
            mapping[header] = ''
    return mapping


def get_field_choices_grouped():
    """Return grouped list of (section, [ImportFieldDef, ...]) for template dropdowns."""
    groups = []
    seen = {}
    for fdef in IMPORT_FIELD_DEFS:
        if fdef.section not in seen:
            seen[fdef.section] = []
            groups.append((fdef.section, seen[fdef.section]))
        seen[fdef.section].append(fdef)
    return groups
