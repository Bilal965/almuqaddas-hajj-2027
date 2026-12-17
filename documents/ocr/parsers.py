"""Document type classifier and field extractors for Passport (Front/Back), PAN Card, and Aadhaar (Front/Back)."""
import datetime
import re
from .mrz import parse_td3_mrz
from .providers import OCRLine

INDIAN_STATES = {
    'andhra pradesh': 'Andhra Pradesh',
    'arunachal pradesh': 'Arunachal Pradesh',
    'assam': 'Assam',
    'bihar': 'Bihar',
    'chhattisgarh': 'Chhattisgarh',
    'goa': 'Goa',
    'gujarat': 'Gujarat',
    'haryana': 'Haryana',
    'himachal pradesh': 'Himachal Pradesh',
    'jharkhand': 'Jharkhand',
    'karnataka': 'Karnataka',
    'kerala': 'Kerala',
    'madhya pradesh': 'Madhya Pradesh',
    'maharashtra': 'Maharashtra',
    'maharastra': 'Maharashtra',
    'manipur': 'Manipur',
    'meghalaya': 'Meghalaya',
    'mizoram': 'Mizoram',
    'nagaland': 'Nagaland',
    'odisha': 'Odisha',
    'orissa': 'Odisha',
    'punjab': 'Punjab',
    'rajasthan': 'Rajasthan',
    'sikkim': 'Sikkim',
    'tamil nadu': 'Tamil Nadu',
    'tamilnadu': 'Tamil Nadu',
    'telangana': 'Telangana',
    'tripura': 'Tripura',
    'uttar pradesh': 'Uttar Pradesh',
    'uttarakhand': 'Uttarakhand',
    'west bengal': 'West Bengal',
    'delhi': 'Delhi',
    'new delhi': 'Delhi',
    'nct of delhi': 'Delhi',
    'jammu and kashmir': 'Jammu and Kashmir',
    'jammu & kashmir': 'Jammu and Kashmir',
    'ladakh': 'Ladakh',
    'chandigarh': 'Chandigarh',
    'puducherry': 'Puducherry',
    'pondicherry': 'Puducherry',
    'goa': 'Goa',
}

# Verhoeff tables used by UIDAI 12-digit Aadhaar checksum verification
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def is_valid_verhoeff(num_str: str) -> bool:
    if not num_str or not num_str.isdigit():
        return False
    c = 0
    for idx, ch in enumerate(reversed(num_str)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[idx % 8][int(ch)]]
    return c == 0


def _parse_date_str(text: str) -> str | None:
    if not text:
        return None
    clean = re.sub(r'[,\s]+', ' ', text.strip())
    formats = (
        '%d/%m/%Y',
        '%d-%m-%Y',
        '%d.%m.%Y',
        '%Y-%m-%d',
        '%Y/%m/%d',
        '%d-%b-%Y',
        '%d-%B-%Y',
        '%d %b %Y',
        '%d %B %Y',
        '%d/%m/%y',
        '%d-%m-%y',
        '%d-%b-%y',
    )
    pattern = (
        r'(\d{4}[/\-]\d{2}[/\-]\d{2}'
        r'|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}'
        r'|\d{1,2}[\-\s]+[A-Za-z]{3,9}[\-\s]+\d{2,4})'
    )
    for m in re.finditer(pattern, clean):
        token = re.sub(r'\s+', ' ', m.group(1).strip())
        for fmt in formats:
            try:
                return datetime.datetime.strptime(token, fmt).date().isoformat()
            except ValueError:
                continue
    return None


def _split_full_name(full_name: str) -> tuple[str, str]:
    parts = [p for p in re.split(r'\s+', (full_name or '').strip()) if p]
    if not parts:
        return '', ''
    if len(parts) == 1:
        return parts[0].title(), ''
    surname = parts[-1].title()
    given = ' '.join(parts[:-1]).title()
    return given, surname


def _find_line_and_conf(lines: list[OCRLine], pattern: str, flags: int = re.IGNORECASE) -> tuple[str, float]:
    rx = re.compile(pattern, flags)
    for ln in lines:
        m = rx.search(ln.text)
        if m:
            val = m.group(1).strip() if m.lastindex else m.group(0).strip()
            return val, ln.confidence or 0.78
    return '', 0.0


def _extract_label_next_line(lines: list[OCRLine], label_patterns: tuple[str, ...]) -> tuple[str, float]:
    for idx, ln in enumerate(lines):
        txt = ln.text.strip()
        for pat in label_patterns:
            m = re.match(pat, txt, flags=re.IGNORECASE)
            if m:
                inline = (m.group(1) if m.lastindex else '').strip(' :.-')
                if inline and not re.match(r'^(name|date|place|sex|gender|father|mother|spouse|address)', inline, re.I):
                    return inline, ln.confidence or 0.78
                if idx + 1 < len(lines):
                    nxt = lines[idx + 1].text.strip()
                    if nxt:
                        return nxt, lines[idx + 1].confidence or 0.74
    return '', 0.0


def parse_structured_address(raw_address: str, has_india_cues: bool = False) -> tuple[dict, dict]:
    """
    Parse an extracted address block into structured CRM address fields.
    Always returns `full_extracted_address` so staff can review/adjust manually when needed.
    """
    cleaned = re.sub(r'\s*\n+\s*', ', ', (raw_address or '').strip())
    cleaned = re.sub(r'\s{2,}', ' ', cleaned).strip(' ,.')
    if not cleaned:
        return {}, {}

    fields: dict[str, str] = {'full_extracted_address': cleaned}
    confs: dict[str, float] = {'full_extracted_address': 0.80}

    # Remove leading S/O, D/O, W/O, C/O relation prefix before house/building tokens
    working = re.sub(r'^(?:C/O|S/O|D/O|W/O)\s*[:.\-]?\s*[^,]+,\s*', '', cleaned, flags=re.IGNORECASE).strip()

    # Extract 6-digit Indian PIN code (3+3 spaces allowed like 400 003)
    pin_match = re.search(r'\b([1-9]\d{2}\s?\d{3})\b', working)
    if pin_match:
        pin = pin_match.group(1).replace(' ', '')
        fields['pin_code'] = pin
        confs['pin_code'] = 0.88
        has_india_cues = True

    lower_working = working.lower()
    if re.search(r'\bindia\b', lower_working) or has_india_cues:
        fields['country'] = 'India'
        confs['country'] = 0.90 if re.search(r'\bindia\b', lower_working) else 0.78

    # Match Indian state / UT
    for key_lower, canonical_state in sorted(INDIAN_STATES.items(), key=lambda kv: -len(kv[0])):
        if re.search(r'\b' + re.escape(key_lower) + r'\b', lower_working):
            fields['state'] = canonical_state
            confs['state'] = 0.86
            if 'country' not in fields:
                fields['country'] = 'India'
                confs['country'] = 0.80
            break

    # Extract explicit Dist / District token if present
    dist_match = re.search(r'(?:Dist(?:rict)?)\s*[:.\-]?\s*([A-Za-z ]{2,40})', working, flags=re.IGNORECASE)
    if dist_match:
        fields['district'] = dist_match.group(1).strip(' ,.').title()
        confs['district'] = 0.82

    # Strip trailing PIN, India, and State tokens before splitting comma-separated segments
    stripped = working
    stripped = re.sub(r'\b[1-9]\d{2}\s?\d{3}\b', '', stripped)
    stripped = re.sub(r'\bIndia\b', '', stripped, flags=re.IGNORECASE)
    if fields.get('state'):
        stripped = re.sub(r'\b' + re.escape(fields['state']) + r'\b', '', stripped, flags=re.IGNORECASE)
    if dist_match:
        stripped = stripped.replace(dist_match.group(0), '')

    tokens = [re.sub(r'^[\s,\-]+|[\s,\-]+$', '', t) for t in stripped.split(',')]
    tokens = [t for t in tokens if t and not re.match(r'^[\-_.,\s]+$', t)]

    if tokens:
        # Check for floor token anywhere in early tokens
        remaining_tokens = []
        for idx, tok in enumerate(tokens):
            floor_match = re.search(
                r'\b(\d+(?:st|nd|rd|th)?\s*Floor|Ground\s*Floor|First\s*Floor|Second\s*Floor|Third\s*Floor|Flat\s*No\.?\s*\w+)\b',
                tok,
                flags=re.IGNORECASE,
            )
            if floor_match and 'floor_number' not in fields and idx <= 2:
                fields['floor_number'] = floor_match.group(1).strip()
                confs['floor_number'] = 0.76
                leftover = tok.replace(floor_match.group(0), '').strip(' ,.-')
                if leftover:
                    remaining_tokens.append(leftover)
            else:
                remaining_tokens.append(tok)

        tokens = remaining_tokens
        if tokens:
            first_tok = tokens[0]
            if re.match(r'^(?:H\.?\s*No\.?|House|Flat|Room|Plot|Door|Bldg|#|\d+[A-Za-z/-]*\b)', first_tok, flags=re.IGNORECASE):
                house_val = re.sub(r'^(?:H\.?\s*No\.?|House\s*No\.?)\s*[:.\-]?\s*', '', first_tok, flags=re.IGNORECASE).strip()
                fields['house_number'] = house_val or first_tok
                confs['house_number'] = 0.78
                tokens = tokens[1:]
            elif re.match(r'^(\d+[A-Za-z/-]*)\s+(.+)$', first_tok):
                m_h = re.match(r'^(\d+[A-Za-z/-]*)\s+(.+)$', first_tok)
                fields['house_number'] = m_h.group(1).strip()
                confs['house_number'] = 0.74
                tokens[0] = m_h.group(2).strip()

        if tokens:
            # Last remaining token is typically City/Town (or District if city already present)
            if len(tokens) >= 1 and 'city' not in fields:
                fields['city'] = tokens[-1].title()
                confs['city'] = 0.76
                if len(tokens) >= 2:
                    fields['area_locality'] = tokens[-2]
                    confs['area_locality'] = 0.74
                    if len(tokens) >= 3:
                        fields['street_building'] = ', '.join(tokens[:-2])
                        confs['street_building'] = 0.74
            if 'district' not in fields and fields.get('city'):
                fields['district'] = fields['city']
                confs['district'] = 0.65

    return fields, confs


def detect_document_type(lines: list[OCRLine], fallback_type: str = '') -> str:
    """Identify identity, visa, flight ticket, insurance, or agreement document type from OCR text cues."""
    joined = '\n'.join(ln.text for ln in lines).upper()
    if 'INCOME TAX DEPARTMENT' in joined or 'PERMANENT ACCOUNT NUMBER' in joined or re.search(r'\b[A-Z]{5}\d{4}[A-Z]\b', joined):
        return 'PAN_CARD'
    if 'UNIQUE IDENTIFICATION AUTHORITY' in joined or 'MERA AADHAAR' in joined or 'YEAR OF BIRTH' in joined or 'AADHAAR' in joined:
        if 'ADDRESS' in joined or 'S/O' in joined or 'D/O' in joined or 'W/O' in joined or 'C/O' in joined:
            return 'AADHAAR_BACK'
        return 'AADHAAR_FRONT'
    if (
        'VISA NO' in joined
        or 'VISA NUMBER' in joined
        or 'UMRAH VISA' in joined
        or 'ENTRY VISA' in joined
        or 'MOFA' in joined
        or ('KINGDOM OF SAUDI ARABIA' in joined and ('VISA' in joined or 'DURATION OF STAY' in joined or 'ENTRY' in joined))
    ):
        return 'VISA'
    if (
        'E-TICKET' in joined
        or 'ELECTRONIC TICKET' in joined
        or 'BOARDING PASS' in joined
        or (('PNR' in joined or 'BOOKING REFERENCE' in joined) and ('FLIGHT' in joined or 'AIRLINE' in joined or 'DEPARTURE' in joined))
        or ('TICKET NUMBER' in joined and ('FLIGHT' in joined or 'AIRPORT' in joined or 'BAGGAGE' in joined))
    ):
        return 'FLIGHT_TICKET'
    if (
        'TRAVEL INSURANCE' in joined
        or 'INSURANCE CERTIFICATE' in joined
        or 'CERTIFICATE OF INSURANCE' in joined
        or (('POLICY NO' in joined or 'POLICY NUMBER' in joined) and ('COVERAGE' in joined or 'SUM INSURED' in joined or 'EMERGENCY ASSISTANCE' in joined or 'INSURANCE' in joined))
    ):
        return 'INSURANCE'
    if (
        'MODEL AGREEMENT' in joined
        or 'AGREEMENT NUMBER' in joined
        or (('ADVANCE PAYMENT' in joined or 'REMAINING BALANCE' in joined or 'PACKAGE AMOUNT' in joined) and ('AGREEMENT' in joined or 'TERMS AND CONDITIONS' in joined))
    ):
        return 'AGREEMENT'
    if 'P<' in joined or ('PASSPORT' in joined and ('REPUBLIC OF INDIA' in joined or 'DATE OF EXPIRY' in joined or 'GIVEN NAME' in joined)):
        return 'PASSPORT_FRONT'
    if 'NAME OF FATHER' in joined or 'NAME OF SPOUSE' in joined or 'OLD PASSPORT' in joined or 'FILE NO' in joined:
        return 'PASSPORT_BACK'
    if fallback_type:
        return fallback_type
    return 'OTHER'


def extract_passport_front(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract Passport Front fields combining MRZ + Visual Inspection Zone labels."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}
    texts = [ln.text for ln in lines]

    mrz_res = parse_td3_mrz(texts)
    if mrz_res:
        fields.update(mrz_res.get('fields', {}))
        confs.update(mrz_res.get('confidences', {}))

    # Visual Inspection Zone fallback & enrichment (Old: V2792612, New: VA792612, lowercase/spaced tolerant)
    if 'passport_number' not in fields:
        pp_lbl, c_lbl = _extract_label_next_line(lines, (r'^Passport\s*(?:No|Number)\.?[:.\-]?\s*(.*)$',))
        lbl_cleaned = re.sub(r'\s+', '', pp_lbl or '').upper()
        if re.match(r'^(?:[A-Z]{2}\d{6}|[A-Z]\d{7}|[A-Z0-9]{6,15})$', lbl_cleaned):
            fields['passport_number'] = lbl_cleaned
            confs['passport_number'] = round(min(0.90, c_lbl or 0.85), 3)
        else:
            pp, c = _find_line_and_conf(
                lines,
                r'\b([A-Za-z]{2}\s?\d{6}|[A-Za-z]\s?\d{7}|[A-Za-z]{1,2}\d{6,8})\b',
            )
            if pp:
                fields['passport_number'] = re.sub(r'\s+', '', pp).upper()
                confs['passport_number'] = round(min(0.86, c), 3)

    if 'surname' not in fields:
        val, c = _extract_label_next_line(lines, (r'^Surname(?:\s*/.*)?[:.\-]?\s*(.*)$',))
        if val:
            fields['surname'] = val.title()
            confs['surname'] = c

    if 'given_name' not in fields:
        val, c = _extract_label_next_line(lines, (r'^Given\s+Name(?:s)?(?:\s*\(s\))?[:.\-]?\s*(.*)$',))
        if val:
            fields['given_name'] = val.title()
            fields['full_name'] = val.title()
            confs['given_name'] = c
            confs['full_name'] = c

    if 'full_name' not in fields and (fields.get('given_name') or fields.get('surname')):
        fields['full_name'] = fields.get('given_name') or fields.get('surname', '')
        confs['full_name'] = max(confs.get('given_name', 0.7), confs.get('surname', 0.7))

    if 'date_of_birth' not in fields:
        val, c = _extract_label_next_line(lines, (r'^Date\s+of\s+Birth[:.\-]?\s*(.*)$',))
        iso = _parse_date_str(val)
        if iso:
            fields['date_of_birth'] = iso
            confs['date_of_birth'] = c

    val_pob, c_pob = _extract_label_next_line(lines, (r'^Place\s+of\s+Birth[:.\-]?\s*(.*)$',))
    if val_pob:
        fields['place_of_birth'] = val_pob.title()
        confs['place_of_birth'] = c_pob

    val_poi, c_poi = _extract_label_next_line(lines, (r'^Place\s+of\s+Issue[:.\-]?\s*(.*)$',))
    if val_poi:
        fields['passport_issue_place'] = val_poi.title()
        confs['passport_issue_place'] = c_poi

    val_doi, c_doi = _extract_label_next_line(lines, (r'^Date\s+of\s+Issue[:.\-]?\s*(.*)$',))
    iso_doi = _parse_date_str(val_doi)
    if iso_doi:
        fields['passport_issue_date'] = iso_doi
        confs['passport_issue_date'] = c_doi

    if 'passport_expiry_date' not in fields:
        val_doe, c_doe = _extract_label_next_line(lines, (r'^Date\s+of\s+Expiry[:.\-]?\s*(.*)$',))
        iso_doe = _parse_date_str(val_doe)
        if iso_doe:
            fields['passport_expiry_date'] = iso_doe
            confs['passport_expiry_date'] = c_doe

    if 'gender' not in fields:
        val_sex, c_sex = _extract_label_next_line(lines, (r'^(?:Sex|Gender)[:.\-]?\s*(.*)$',))
        if val_sex:
            up = val_sex.strip().upper()
            if up.startswith('M'):
                fields['gender'] = 'Male'
            elif up.startswith('F'):
                fields['gender'] = 'Female'
            if 'gender' in fields:
                confs['gender'] = c_sex

    if 'nationality' not in fields:
        val_nat, c_nat = _extract_label_next_line(lines, (r'^Nationality[:.\-]?\s*(.*)$',))
        if val_nat:
            fields['nationality'] = val_nat.title()
            confs['nationality'] = c_nat

    val_ptype, c_ptype = _extract_label_next_line(lines, (r'^(?:Passport\s*)?Type[:.\-]?\s*(.*)$',))
    if val_ptype:
        fields['passport_type'] = val_ptype.strip()
        confs['passport_type'] = c_ptype

    val_auth, c_auth = _extract_label_next_line(lines, (r'^(?:Issuing\s*Authority|Authority)[:.\-]?\s*(.*)$',))
    if val_auth:
        fields['passport_issuing_authority'] = val_auth.strip().title()
        confs['passport_issuing_authority'] = c_auth
    elif 'passport_issuing_authority' not in fields:
        for ln in lines:
            up_ln = ln.text.upper()
            if 'MINISTRY OF EXTERNAL AFFAIRS' in up_ln or 'REPUBLIC OF INDIA' in up_ln or re.search(r'\bRPO\s+[A-Z]+', up_ln):
                fields['passport_issuing_authority'] = ln.text.strip().title()
                confs['passport_issuing_authority'] = ln.confidence or 0.78
                break

    val_f, c_f = _extract_label_next_line(lines, (r'^(?:Name\s+of\s+Father|Father\'?s?\s+Name)[:.\-]?\s*(.*)$',))
    if val_f:
        fields['father_name'] = val_f.title()
        confs['father_name'] = c_f
    val_m, c_m = _extract_label_next_line(lines, (r'^(?:Name\s+of\s+Mother|Mother\'?s?\s+Name)[:.\-]?\s*(.*)$',))
    if val_m:
        fields['mother_name'] = val_m.title()
        confs['mother_name'] = c_m

    if (fields.get('given_name') or fields.get('surname')) and not fields.get('passport_holder_name'):
        fields['passport_holder_name'] = ' '.join(
            p for p in (fields.get('given_name', ''), fields.get('surname', '')) if p
        ).strip()
        confs['passport_holder_name'] = confs.get('full_name', 0.80)

    # Secondary date sweep if issue/expiry labels couldn't match inline (passport pages typically list DOB, DOI, DOE in chronological order)
    if not fields.get('passport_issue_date') or not fields.get('passport_expiry_date'):
        found_dates = []
        for ln in lines:
            iso = _parse_date_str(ln.text)
            if iso and iso not in found_dates:
                found_dates.append((iso, ln.confidence or 0.72))
        if len(found_dates) >= 3 and not fields.get('passport_issue_date'):
            sorted_d = sorted(found_dates, key=lambda x: x[0])
            if not fields.get('date_of_birth'):
                fields['date_of_birth'] = sorted_d[0][0]
                confs['date_of_birth'] = sorted_d[0][1]
            if not fields.get('passport_issue_date'):
                fields['passport_issue_date'] = sorted_d[-2][0]
                confs['passport_issue_date'] = sorted_d[-2][1]
            if not fields.get('passport_expiry_date'):
                fields['passport_expiry_date'] = sorted_d[-1][0]
                confs['passport_expiry_date'] = sorted_d[-1][1]

    if fields.get('nationality', '').lower() == 'indian':
        fields['nationality'] = 'India'

    return fields, confs, ''


def extract_passport_back(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract parent/spouse names and optional address from Passport Back Page."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}

    father_val, father_c = _extract_label_next_line(
        lines,
        (
            r'^(?:Name|Nam\s*e)\s+of\s+Father(?:\s*/\s*Legal\s*Guardian)?[:.\-]?\s*(.*)$',
            r'^Father\'?s?\s+Name[:.\-]?\s*(.*)$',
        ),
    )
    if father_val:
        fields['father_name'] = father_val.title()
        confs['father_name'] = father_c

    spouse_val, spouse_c = _extract_label_next_line(
        lines,
        (r'^Name\s+of\s+Spouse[:.\-]?\s*(.*)$', r'^Spouse\s+Name[:.\-]?\s*(.*)$'),
    )
    mother_val, mother_c = _extract_label_next_line(
        lines,
        (r'^Name\s+of\s+Mother[:.\-]?\s*(.*)$', r'^Mother\'?s?\s+Name[:.\-]?\s*(.*)$'),
    )
    if mother_val:
        fields['mother_name'] = mother_val.title()
        confs['mother_name'] = mother_c
    if spouse_val:
        fields['parent_spouse_name'] = spouse_val.title()
        confs['parent_spouse_name'] = spouse_c
    elif father_val:
        fields['parent_spouse_name'] = father_val.title()
        confs['parent_spouse_name'] = father_c
    elif mother_val:
        fields['parent_spouse_name'] = mother_val.title()
        confs['parent_spouse_name'] = mother_c

    # Optional address block on passport back page (many passports omit it)
    addr_lines: list[str] = []
    capture = False
    for ln in lines:
        txt = ln.text.strip()
        if re.match(r'^Address\s*[:.\-]?', txt, flags=re.IGNORECASE):
            capture = True
            rest = re.sub(r'^Address\s*[:.\-]?\s*', '', txt, flags=re.IGNORECASE).strip()
            if rest:
                addr_lines.append(rest)
            continue
        if capture:
            if re.match(r'^(File\s*No|Old\s*Passport|Date\s*of\s*Issue|Place\s*of\s*Issue|PIN\b)', txt, flags=re.IGNORECASE):
                if txt.upper().startswith('PIN') and re.search(r'\d{5,6}', txt):
                    addr_lines.append(txt)
                break
            addr_lines.append(txt)

    full_addr = ''
    if addr_lines:
        raw_addr = ', '.join(addr_lines)
        has_india = any('INDIA' in ln.text.upper() or re.search(r'\b[1-9]\d{5}\b', ln.text) for ln in lines)
        addr_fields, addr_confs = parse_structured_address(raw_addr, has_india_cues=has_india)
        full_addr = addr_fields.pop('full_extracted_address', raw_addr)
        fields.update(addr_fields)
        confs.update(addr_confs)

    return fields, confs, full_addr


def _normalize_pan_candidate(raw: str) -> str:
    s = re.sub(r'[^A-Z0-9]', '', (raw or '').upper())
    if len(s) != 10:
        return ''
    to_alpha = {'0': 'O', '1': 'I', '5': 'S', '8': 'B', '2': 'Z'}
    to_digit = {'O': '0', 'Q': '0', 'D': '0', 'I': '1', 'L': '1', 'S': '5', 'B': '8', 'Z': '2'}
    out = []
    for idx, ch in enumerate(s):
        if idx < 5 or idx == 9:
            out.append(to_alpha.get(ch, ch) if ch.isdigit() else ch)
        else:
            out.append(to_digit.get(ch, ch) if ch.isalpha() else ch)
    fixed = ''.join(out)
    return fixed if re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', fixed) else ''


def extract_pan_card(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract PAN Number, Full Name, Father's Name, and Date of Birth from PAN Card."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}

    for ln in lines:
        for tok in re.findall(r'[A-Za-z0-9]{10}', ln.text.replace(' ', '')):
            pan = _normalize_pan_candidate(tok)
            if pan:
                fields['pan_number'] = pan
                confs['pan_number'] = max(0.85, ln.confidence or 0.88)
                break
        if 'pan_number' in fields:
            break

    # Labeled name & father's name first (modern e-PAN layout)
    name_val, name_c = _extract_label_next_line(lines, (r'^(?:Name|/Name)[:.\-]?\s*(.*)$',))
    father_val, father_c = _extract_label_next_line(lines, (r'^(?:Father\'?s?\s*Name|/Father\'?s?\s*Name)[:.\-]?\s*(.*)$',))

    # Fallback: uppercase name lines on older physical PAN card layouts
    ignore_rx = re.compile(
        r'(INCOME\s*TAX|GOVT\.?\s*OF\s*INDIA|PERMANENT\s*ACCOUNT|ACCOUNT\s*NUMBER|DEPARTMENT|SIGNATURE|DATE\s*OF\s*BIRTH)',
        re.IGNORECASE,
    )
    if not name_val or not father_val:
        candidate_names: list[tuple[str, float]] = []
        for ln in lines:
            t = ln.text.strip()
            if ignore_rx.search(t) or fields.get('pan_number', '') in t.replace(' ', ''):
                continue
            if _parse_date_str(t):
                continue
            if re.match(r'^[A-Za-z][A-Za-z .\']{2,50}$', t) and not t.lower().startswith(('name', 'father', 'dob')):
                candidate_names.append((t.title(), ln.confidence or 0.76))
        if not name_val and candidate_names:
            name_val, name_c = candidate_names[0]
        if not father_val and len(candidate_names) >= 2:
            father_val, father_c = candidate_names[1]

    if name_val:
        given, surname = _split_full_name(name_val)
        fields['full_name'] = given or name_val.title()
        confs['full_name'] = name_c
        if surname:
            fields['surname'] = surname
            confs['surname'] = name_c

    if father_val:
        fields['father_name'] = father_val.title()
        confs['father_name'] = father_c

    for ln in lines:
        iso_dob = _parse_date_str(ln.text)
        if iso_dob:
            fields['date_of_birth'] = iso_dob
            fields['pan_dob'] = iso_dob
            confs['date_of_birth'] = ln.confidence or 0.84
            confs['pan_dob'] = confs['date_of_birth']
            break

    if name_val:
        fields['pan_holder_name'] = name_val.title()
        confs['pan_holder_name'] = name_c or 0.80
    elif fields.get('full_name'):
        fields['pan_holder_name'] = ' '.join(
            p for p in (fields.get('full_name', ''), fields.get('surname', '')) if p
        ).strip()
        confs['pan_holder_name'] = confs.get('full_name', 0.78)
    if fields.get('father_name'):
        fields['pan_father_name'] = fields['father_name']
        confs['pan_father_name'] = confs.get('father_name', 0.78)
    fields['document_type_label'] = 'PAN Card'
    confs['document_type_label'] = 0.90

    return fields, confs, ''


def extract_aadhaar_front(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract Aadhaar Number, Name, DOB/Year of Birth, and Gender from Aadhaar Front."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}

    joined_upper = ' '.join(ln.text.upper() for ln in lines)
    has_india = any(k in joined_upper for k in ('GOVERNMENT OF INDIA', 'UNIQUE IDENTIFICATION', 'AADHAAR', 'VID'))
    if has_india:
        fields['country'] = 'India'
        confs['country'] = 0.85

    # Extract 12-digit Aadhaar (4 4 4 or 12 consecutive digits, ignoring 16-digit VID)
    for ln in lines:
        txt = ln.text.strip()
        if 'VID' in txt.upper():
            continue
        m = re.search(r'(?<!\d)(\d{4}[\s\-]?\d{4}[\s\-]?\d{4})(?!\d)', txt)
        if m:
            digits = re.sub(r'\D', '', m.group(1))
            if len(digits) == 12:
                verhoeff_ok = is_valid_verhoeff(digits)
                fields['aadhaar_number'] = digits
                confs['aadhaar_number'] = round(max(0.92 if verhoeff_ok else 0.78, ln.confidence or 0.80), 3)
                break

    # DOB or Year of Birth
    for ln in lines:
        txt = ln.text.strip()
        if re.search(r'DOB|Date\s*of\s*Birth|Birth', txt, flags=re.IGNORECASE):
            iso_dob = _parse_date_str(txt)
            if iso_dob:
                fields['date_of_birth'] = iso_dob
                confs['date_of_birth'] = ln.confidence or 0.86
                break
        yob = re.search(r'(?:Year\s*of\s*Birth|YOB)\s*[:.\-]?\s*((?:19|20)\d{2})', txt, flags=re.IGNORECASE)
        if yob:
            fields['aadhaar_year_of_birth'] = yob.group(1)
            confs['aadhaar_year_of_birth'] = ln.confidence or 0.82
            break

    # Gender
    for ln in lines:
        m_g = re.search(r'\b(MALE|FEMALE|TRANSGENDER)\b', ln.text, flags=re.IGNORECASE)
        if m_g:
            fields['gender'] = m_g.group(1).title()
            confs['gender'] = ln.confidence or 0.88
            break

    # Name: labeled Name or line immediately preceding DOB / Year of Birth
    name_val, name_c = _extract_label_next_line(lines, (r'^Name[:.\-]?\s*(.*)$',))
    ignore_aadhaar = re.compile(
        r'(GOVERNMENT|INDIA|UNIQUE|IDENTIFICATION|AUTHORITY|AADHAAR|MERA|PEHCHAN|ENROLMENT|DOB|YEAR\s*OF\s*BIRTH|MALE|FEMALE|VID)',
        re.IGNORECASE,
    )
    if not name_val:
        dob_idx = next(
            (i for i, l in enumerate(lines) if re.search(r'DOB|Year\s*of\s*Birth|YOB', l.text, re.I)),
            None,
        )
        if dob_idx is not None and dob_idx > 0:
            for j in range(dob_idx - 1, -1, -1):
                cand = lines[j].text.strip()
                if not ignore_aadhaar.search(cand) and re.match(r'^[A-Za-z][A-Za-z .\']{2,55}$', cand):
                    name_val, name_c = cand, (lines[j].confidence or 0.80)
                    break
        if not name_val:
            for ln in lines:
                cand = ln.text.strip()
                if not ignore_aadhaar.search(cand) and re.match(r'^[A-Za-z][A-Za-z .\']{2,55}$', cand):
                    name_val, name_c = cand, (ln.confidence or 0.75)
                    break

    if name_val:
        given, surname = _split_full_name(name_val)
        fields['full_name'] = given or name_val.title()
        fields['aadhaar_holder_name'] = name_val.title()
        confs['full_name'] = name_c
        confs['aadhaar_holder_name'] = name_c
        if surname:
            fields['surname'] = surname
            confs['surname'] = name_c

    if fields.get('date_of_birth'):
        fields['aadhaar_dob'] = fields['date_of_birth']
        confs['aadhaar_dob'] = confs.get('date_of_birth', 0.84)
    if fields.get('gender'):
        fields['aadhaar_gender'] = fields['gender']
        confs['aadhaar_gender'] = confs.get('gender', 0.85)
    fields['document_type_label'] = 'Aadhaar Card'
    confs['document_type_label'] = 0.90

    return fields, confs, ''


def extract_aadhaar_back(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract structured address components and full review block from Aadhaar Back Side."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}

    joined_upper = ' '.join(ln.text.upper() for ln in lines)
    has_india = any(k in joined_upper for k in ('UNIQUE IDENTIFICATION', 'UIDAI', 'AADHAAR', 'INDIA'))

    # Optional Aadhaar number if shown on back
    for ln in lines:
        if 'VID' in ln.text.upper():
            continue
        m = re.search(r'(?<!\d)(\d{4}[\s\-]?\d{4}[\s\-]?\d{4})(?!\d)', ln.text)
        if m:
            digits = re.sub(r'\D', '', m.group(1))
            if len(digits) == 12:
                fields['aadhaar_number'] = digits
                confs['aadhaar_number'] = max(0.90 if is_valid_verhoeff(digits) else 0.76, ln.confidence or 0.78)
                break

    # Extract address lines after Address / C/O / S/O / D/O / W/O
    addr_lines: list[str] = []
    capture = False
    stop_rx = re.compile(r'^(?:HELP@|WWW\.|TOLL\s*FREE|VID\b|1947\b|\d{4}\s?\d{4}\s?\d{4}$)', re.IGNORECASE)
    for ln in lines:
        txt = ln.text.strip()
        if re.match(r'^(?:Address|C/O|S/O|D/O|W/O)\b', txt, flags=re.IGNORECASE):
            capture = True
            cleaned = re.sub(r'^Address\s*[:.\-]?\s*', '', txt, flags=re.IGNORECASE).strip()
            if cleaned:
                addr_lines.append(cleaned)
            continue
        if capture:
            if stop_rx.search(txt):
                break
            addr_lines.append(txt)
            if re.search(r'\b[1-9]\d{2}\s?\d{3}\b', txt):
                # Keep one possible country line if right after PIN
                continue

    if not addr_lines:
        # Fallback: take non-header lines containing digits/PIN
        addr_lines = [
            ln.text.strip()
            for ln in lines
            if not re.search(r'(UNIQUE\s*IDENTIFICATION|AUTHORITY|HELP@|WWW\.|AADHAAR)', ln.text, re.I)
            and not re.match(r'^\d{4}\s?\d{4}\s?\d{4}$', ln.text.strip())
        ]

    raw_addr = ', '.join(addr_lines).strip()
    addr_fields, addr_confs = parse_structured_address(raw_addr, has_india_cues=has_india)
    full_addr = addr_fields.pop('full_extracted_address', raw_addr)
    fields.update(addr_fields)
    confs.update(addr_confs)

    return fields, confs, full_addr


def _extract_passport_ref(lines: list[OCRLine]) -> tuple[str, float]:
    """Extract Old (V2792612) or New (VA792612) Indian/international passport reference from document lines."""
    val, conf = _extract_label_next_line(
        lines,
        (r'^(?:Passport\s*(?:No|Number)\.?|PP\s*No\.?)[:.\-]?\s*(.*)$',),
    )
    cleaned = re.sub(r'\s+', '', val or '').upper()
    if re.match(r'^(?:[A-Z]{2}\d{6}|[A-Z]\d{7}|[A-Z0-9]{6,15})$', cleaned):
        return cleaned, round(min(0.92, conf or 0.85), 3)

    for ln in lines:
        if re.search(r'\bPassport\b', ln.text, re.I):
            m = re.search(r'\b([A-Za-z]{2}\s?\d{6}|[A-Za-z]\s?\d{7}|[A-Za-z0-9]{7,10})\b', ln.text)
            if m:
                cand = re.sub(r'\s+', '', m.group(1)).upper()
                if any(ch.isdigit() for ch in cand):
                    return cand, round(min(0.88, ln.confidence or 0.82), 3)
    return '', 0.0


def _extract_labeled_date(lines: list[OCRLine], label_patterns: tuple[str, ...]) -> tuple[str, float]:
    val, conf = _extract_label_next_line(lines, label_patterns)
    if val:
        iso = _parse_date_str(val)
        if iso:
            return iso, conf or 0.82
    return '', 0.0


def _extract_amount_str(raw: str) -> str:
    if not raw:
        return ''
    m = re.search(r'(?:INR|USD|SAR|EUR|GBP|AED|Rs\.?|₹|\$)?\s*([0-9][0-9,]*(?:\.\d{1,2})?)', raw, re.I)
    if m:
        return m.group(1).replace(',', '').strip()
    return ''


def extract_visa(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract Saudi Umrah / travel visa details."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}

    vno, vc = _extract_label_next_line(
        lines,
        (
            r'^(?:Visa\s*(?:No|Number)|Entry\s*Visa\s*No|Application\s*(?:No|Number))[:.\-]?\s*(.*)$',
        ),
    )
    if vno:
        vno_clean = re.sub(r'[^A-Za-z0-9/\-]', '', vno).upper()
        if vno_clean:
            fields['visa_number'] = vno_clean
            confs['visa_number'] = vc or 0.86

    holder, hc = _extract_label_next_line(
        lines,
        (
            r'^(?:Visa\s*Holder\s*Name|Holder\s*Name|Full\s*Name|Applicant\s*Name|Name)[:.\-]?\s*(.*)$',
        ),
    )
    if holder:
        fields['visa_holder_name'] = holder.title()
        confs['visa_holder_name'] = hc or 0.82

    pp_no, pp_c = _extract_passport_ref(lines)
    if pp_no:
        fields['passport_number'] = pp_no
        confs['passport_number'] = pp_c

    vtype, vtc = _extract_label_next_line(lines, (r'^Visa\s*Type[:.\-]?\s*(.*)$',))
    if vtype:
        fields['visa_type'] = vtype.title()
        confs['visa_type'] = vtc or 0.82

    vcat, vcc = _extract_label_next_line(lines, (r'^(?:Visa\s*Category|Category|Purpose)[:.\-]?\s*(.*)$',))
    if vcat:
        fields['visa_category'] = vcat.title()
        confs['visa_category'] = vcc or 0.80
    elif any('UMRAH' in ln.text.upper() for ln in lines):
        fields['visa_category'] = 'Umrah'
        confs['visa_category'] = 0.84
        fields.setdefault('visa_type', 'Umrah Visa')
        confs.setdefault('visa_type', 0.80)
    elif any('HAJJ' in ln.text.upper() for ln in lines):
        fields['visa_category'] = 'Hajj'
        confs['visa_category'] = 0.84

    issue_iso, ic = _extract_labeled_date(
        lines,
        (r'^(?:Visa\s*Issue\s*Date|Date\s*of\s*Issue|Issue\s*Date|Issued\s*On)[:.\-]?\s*(.*)$',),
    )
    if issue_iso:
        fields['visa_issue_date'] = issue_iso
        confs['visa_issue_date'] = ic

    exp_iso, ec = _extract_labeled_date(
        lines,
        (r'^(?:Visa\s*Expiry\s*Date|Date\s*of\s*Expiry|Expiry\s*Date|Valid\s*(?:Until|Till|Upto))[:.\-]?\s*(.*)$',),
    )
    if exp_iso:
        fields['visa_expiry_date'] = exp_iso
        confs['visa_expiry_date'] = ec

    entry_val, enc = _extract_label_next_line(lines, (r'^(?:Entry\s*Type|No\.?\s*of\s*Entries|Entries)[:.\-]?\s*(.*)$',))
    if entry_val:
        if 'MULT' in entry_val.upper():
            fields['entry_type'] = 'Multiple'
        elif 'SING' in entry_val.upper():
            fields['entry_type'] = 'Single'
        else:
            fields['entry_type'] = entry_val.title()
        confs['entry_type'] = enc or 0.82
    else:
        joined_u = ' '.join(ln.text.upper() for ln in lines)
        if 'MULTIPLE ENTRY' in joined_u:
            fields['entry_type'] = 'Multiple'
            confs['entry_type'] = 0.80
        elif 'SINGLE ENTRY' in joined_u:
            fields['entry_type'] = 'Single'
            confs['entry_type'] = 0.80

    dur_val, dc = _extract_label_next_line(lines, (r'^(?:Duration\s*of\s*Stay|Stay\s*Duration|Validity\s*Days)[:.\-]?\s*(.*)$',))
    if dur_val:
        fields['duration_of_stay'] = dur_val.strip()
        confs['duration_of_stay'] = dc or 0.80

    auth_val, ac = _extract_label_next_line(
        lines,
        (r'^(?:Visa\s*Issuing\s*Authority|Issuing\s*Authority|Issued\s*By|Mission|Embassy)[:.\-]?\s*(.*)$',),
    )
    if auth_val:
        fields['visa_issuing_authority'] = auth_val.title()
        confs['visa_issuing_authority'] = ac or 0.80
    elif any('MINISTRY OF FOREIGN AFFAIRS' in ln.text.upper() or 'KINGDOM OF SAUDI ARABIA' in ln.text.upper() for ln in lines):
        fields['visa_issuing_authority'] = 'Ministry of Foreign Affairs - Kingdom of Saudi Arabia'
        confs['visa_issuing_authority'] = 0.82

    st_val, sc = _extract_label_next_line(lines, (r'^(?:Visa\s*Status|Status)[:.\-]?\s*(.*)$',))
    if st_val:
        fields['visa_status'] = st_val.title()
        confs['visa_status'] = sc or 0.78

    rem_val, rc = _extract_label_next_line(lines, (r'^(?:Visa\s*Remarks|Remarks|Notes|Sponsor)[:.\-]?\s*(.*)$',))
    if rem_val:
        fields['visa_remarks'] = rem_val.strip()
        confs['visa_remarks'] = rc or 0.75

    return fields, confs, ''


def extract_flight_ticket(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract airline ticket details supporting onward and return multi-segment itineraries."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}

    pax, pc = _extract_label_next_line(
        lines,
        (r'^(?:Passenger\s*Name|Traveller\s*Name|Passenger|Pax\s*Name|Name)[:.\-]?\s*(.*)$',),
    )
    if pax:
        fields['passenger_name'] = pax.title()
        confs['passenger_name'] = pc or 0.84

    tno, tc = _extract_label_next_line(
        lines,
        (r'^(?:E-?Ticket\s*(?:No|Number)|Ticket\s*(?:No|Number))[:.\-]?\s*(.*)$',),
    )
    if tno:
        tno_clean = re.sub(r'[^A-Za-z0-9\-]', '', tno).upper()
        if tno_clean:
            fields['ticket_number'] = tno_clean
            confs['ticket_number'] = tc or 0.86

    pnr, pnrc = _extract_label_next_line(
        lines,
        (r'^(?:PNR|Booking\s*(?:Reference|Ref|Code)|Confirmation\s*Code)[:.\-]?\s*(.*)$',),
    )
    if pnr:
        m_pnr = re.search(r'([A-Z0-9]{5,8})', pnr.upper())
        fields['pnr'] = m_pnr.group(1) if m_pnr else pnr.strip().upper()
        confs['pnr'] = pnrc or 0.86

    airline, ac = _extract_label_next_line(lines, (r'^(?:Airline\s*Name|Airline|Carrier)[:.\-]?\s*(.*)$',))
    if airline:
        fields['airline_name'] = airline.title()
        confs['airline_name'] = ac or 0.82

    acode, acc = _extract_label_next_line(lines, (r'^Airline\s*Code[:.\-]?\s*(.*)$',))
    if acode:
        fields['airline_code'] = acode.strip().upper()[:10]
        confs['airline_code'] = acc or 0.82

    fno, fnc = _extract_label_next_line(lines, (r'^(?:F[l1i]ight\s*(?:No|Number))[:.\-]?\s*(.*)$',))
    if fno:
        fno_clean = re.sub(r'\s+', ' ', fno.strip().upper())
        fields['flight_number'] = fno_clean
        confs['flight_number'] = fnc or 0.85
        m_code = re.match(r'^([A-Z0-9]{2})\s*\d{2,4}', fno_clean)
        if m_code and 'airline_code' not in fields:
            fields['airline_code'] = m_code.group(1)
            confs['airline_code'] = 0.84

    dep_ap, dac = _extract_label_next_line(
        lines,
        (r'^(?:Departure\s*Airport|From|Origin|Departure\s*(?:City|Place))[:.\-]?\s*(.*)$',),
    )
    if dep_ap:
        fields['departure_airport'] = dep_ap.strip()
        confs['departure_airport'] = dac or 0.82

    arr_ap, aac = _extract_label_next_line(
        lines,
        (r'^(?:Arrival\s*Airport|To|Destination|Arrival\s*(?:City|Place))[:.\-]?\s*(.*)$',),
    )
    if arr_ap:
        fields['arrival_airport'] = arr_ap.strip()
        confs['arrival_airport'] = aac or 0.82

    dep_date, ddc = _extract_labeled_date(lines, (r'^(?:Departure\s*Date|Dep\s*Date|Travel\s*Date)[:.\-]?\s*(.*)$',))
    if dep_date:
        fields['departure_date'] = dep_date
        confs['departure_date'] = ddc

    dep_time, dtc = _extract_label_next_line(lines, (r'^(?:Departure\s*Time|Dep\s*Time)[:.\-]?\s*(.*)$',))
    if dep_time:
        m_t = re.search(r'(\d{1,2}:\d{2}(?:\s*[APMapm]{2})?)', dep_time)
        fields['departure_time'] = m_t.group(1) if m_t else dep_time.strip()
        confs['departure_time'] = dtc or 0.80

    arr_date, adc = _extract_labeled_date(lines, (r'^(?:Arrival\s*Date|Arr\s*Date)[:.\-]?\s*(.*)$',))
    if arr_date:
        fields['arrival_date'] = arr_date
        confs['arrival_date'] = adc

    arr_time, atc = _extract_label_next_line(lines, (r'^(?:Arrival\s*Time|Arr\s*Time)[:.\-]?\s*(.*)$',))
    if arr_time:
        m_t = re.search(r'(\d{1,2}:\d{2}(?:\s*[APMapm]{2})?)', arr_time)
        fields['arrival_time'] = m_t.group(1) if m_t else arr_time.strip()
        confs['arrival_time'] = atc or 0.80

    bag, bc = _extract_label_next_line(lines, (r'^(?:Baggage\s*Allowance|Baggage|Check-?in\s*Baggage)[:.\-]?\s*(.*)$',))
    if bag:
        fields['baggage_allowance'] = bag.strip()
        confs['baggage_allowance'] = bc or 0.80

    seat, sc = _extract_label_next_line(lines, (r'^(?:Seat\s*(?:No|Number)?|Seat)[:.\-]?\s*(.*)$',))
    if seat:
        fields['seat_number'] = seat.strip().upper()[:20]
        confs['seat_number'] = sc or 0.80

    t_issue, tic = _extract_labeled_date(lines, (r'^(?:Ticket\s*Issue\s*Date|Issue\s*Date|Booked\s*On)[:.\-]?\s*(.*)$',))
    if t_issue:
        fields['ticket_issue_date'] = t_issue
        confs['ticket_issue_date'] = tic

    t_stat, tsc = _extract_label_next_line(lines, (r'^(?:Ticket\s*Status|Booking\s*Status|Status)[:.\-]?\s*(.*)$',))
    if t_stat:
        fields['ticket_status'] = t_stat.title()
        confs['ticket_status'] = tsc or 0.80

    # Parse multi-segment / return flight cues (e.g. "Return Flight: SV 773 MED -> BOM 20/06/2026 14:20")
    segments: list[dict] = []
    seg_rx = re.compile(
        r'(?:(?P<dir>Onward|Outbound|Return|Inbound|Segment\s*\d+)\s*[:.\-]?\s*)?'
        r'(?P<flt>[A-Z0-9]{2}[\s\-]?\d{2,4})\s+'
        r'(?P<orig>[A-Z0-9]{3})\s*(?:->|→|to|TO|-|>)\s*(?P<dest>[A-Z0-9]{3})'
        r'(?:\s+(?P<rest>.*))?',
        re.IGNORECASE,
    )
    iata_fix = str.maketrans({'0': 'O', '1': 'I', '5': 'S', '8': 'B'})
    ret_chunks: list[str] = []
    for ln in lines:
        txt = ln.text.strip()
        if re.match(r'^(?:Return\s*F[l1i]ight(?:\s*Details)?|Inbound\s*F[l1i]ight)[:.\-]?', txt, re.I):
            cleaned_ret = re.sub(
                r'^(?:Return\s*F[l1i]ight(?:\s*Details)?|Inbound\s*F[l1i]ight)[:.\-]?\s*',
                '',
                txt,
                flags=re.I,
            ).strip()
            if cleaned_ret:
                ret_chunks.append(cleaned_ret)
        m_seg = seg_rx.search(txt)
        if m_seg:
            orig_code = m_seg.group('orig').upper().translate(iata_fix)
            dest_code = m_seg.group('dest').upper().translate(iata_fix)
            seg = {
                'direction': (m_seg.group('dir') or ('Return' if ret_chunks else f'Segment {len(segments) + 1}')).title(),
                'flight_number': re.sub(r'\s+', ' ', m_seg.group('flt').upper()),
                'departure_airport': orig_code,
                'arrival_airport': dest_code,
                'date': _parse_date_str(m_seg.group('rest') or '') or '',
            }
            segments.append(seg)
            if 'flight_number' not in fields:
                fields['flight_number'] = seg['flight_number']
                confs['flight_number'] = 0.83
                fields.setdefault('airline_code', seg['flight_number'][:2])
                confs.setdefault('airline_code', 0.80)
            if 'departure_airport' not in fields:
                fields['departure_airport'] = seg['departure_airport']
                confs['departure_airport'] = 0.83
            if 'arrival_airport' not in fields:
                fields['arrival_airport'] = seg['arrival_airport']
                confs['arrival_airport'] = 0.83
            if seg['date'] and 'departure_date' not in fields:
                fields['departure_date'] = seg['date']
                confs['departure_date'] = 0.80

    if not ret_chunks and len(segments) >= 2:
        last = segments[-1]
        ret_chunks.append(
            f"{last['flight_number']} ({last['departure_airport']} -> {last['arrival_airport']}"
            + (f" on {last['date']}" if last.get('date') else '')
            + ')'
        )

    if ret_chunks:
        fields['return_flight_details'] = '; '.join(dict.fromkeys(ret_chunks))
        confs['return_flight_details'] = 0.82
    if segments:
        fields['segments_json'] = segments
        confs['segments_json'] = 0.82

    return fields, confs, ''


def extract_travel_insurance(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract travel insurance certificate details."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}

    prov, prc = _extract_label_next_line(
        lines,
        (r'^(?:Insurance\s*Provider|Insurer|Insurance\s*Company|Underwriter|Company\s*Name)[:.\-]?\s*(.*)$',),
    )
    if prov:
        fields['insurance_provider'] = prov.title()
        confs['insurance_provider'] = prc or 0.83

    pol_no, pnc = _extract_label_next_line(
        lines,
        (r'^(?:Policy\s*(?:No|Number)|Certificate\s*(?:No|Number))[:.\-]?\s*(.*)$',),
    )
    if pol_no:
        fields['policy_number'] = re.sub(r'\s+', '', pol_no).upper()
        confs['policy_number'] = pnc or 0.87

    holder, hc = _extract_label_next_line(
        lines,
        (r'^(?:Policy\s*Holder(?:\s*Name)?|Insured\s*Name|Insured\s*Person|Name)[:.\-]?\s*(.*)$',),
    )
    if holder:
        fields['policy_holder_name'] = holder.title()
        confs['policy_holder_name'] = hc or 0.83

    pp_no, pp_c = _extract_passport_ref(lines)
    if pp_no:
        fields['passport_number'] = pp_no
        confs['passport_number'] = pp_c

    ptype, ptc = _extract_label_next_line(lines, (r'^(?:Policy\s*Type|Plan\s*Name|Plan\s*Type|Coverage\s*Plan)[:.\-]?\s*(.*)$',))
    if ptype:
        fields['policy_type'] = ptype.title()
        confs['policy_type'] = ptc or 0.80

    s_iso, sc = _extract_labeled_date(
        lines,
        (r'^(?:Policy\s*Start\s*Date|Start\s*Date|Effective\s*Date|Period\s*From|Cover\s*From)[:.\-]?\s*(.*)$',),
    )
    if s_iso:
        fields['policy_start_date'] = s_iso
        confs['policy_start_date'] = sc

    e_iso, ec = _extract_labeled_date(
        lines,
        (r'^(?:Policy\s*End\s*Date|End\s*Date|Expiry\s*Date|Valid\s*(?:Till|Until|To)|Period\s*To)[:.\-]?\s*(.*)$',),
    )
    if e_iso:
        fields['policy_end_date'] = e_iso
        confs['policy_end_date'] = ec

    cov_raw, cvc = _extract_label_next_line(
        lines,
        (r'^(?:Coverage\s*Amount|Sum\s*Insured|Total\s*Cover(?:age)?|Limit\s*of\s*Liability)[:.\-]?\s*(.*)$',),
    )
    if cov_raw:
        amt = _extract_amount_str(cov_raw)
        fields['coverage_amount'] = amt or cov_raw.strip()
        confs['coverage_amount'] = cvc or 0.82
        curr_m = re.search(r'\b(USD|INR|EUR|GBP|SAR|AED)\b', cov_raw.upper())
        if curr_m:
            fields['coverage_currency'] = curr_m.group(1)
            confs['coverage_currency'] = 0.85
        elif '$' in cov_raw:
            fields['coverage_currency'] = 'USD'
            confs['coverage_currency'] = 0.82
        elif '₹' in cov_raw or 'RS' in cov_raw.upper():
            fields['coverage_currency'] = 'INR'
            confs['coverage_currency'] = 0.82

    if 'coverage_currency' not in fields:
        cur_val, cur_c = _extract_label_next_line(lines, (r'^(?:Coverage\s*Currency|Currency)[:.\-]?\s*(.*)$',))
        if cur_val:
            fields['coverage_currency'] = cur_val.strip().upper()[:12]
            confs['coverage_currency'] = cur_c or 0.82

    emg, emc = _extract_label_next_line(
        lines,
        (r'^(?:Emergency\s*Assistance(?:\s*(?:No|Number))?|Helpline|24x7\s*Assistance)[:.\-]?\s*(.*)$',),
    )
    if emg:
        fields['emergency_assistance_number'] = emg.strip()
        confs['emergency_assistance_number'] = emc or 0.80

    iss_iso, ic = _extract_labeled_date(lines, (r'^(?:Insurance\s*Issue\s*Date|Issue\s*Date|Issued\s*Date)[:.\-]?\s*(.*)$',))
    if iss_iso:
        fields['insurance_issue_date'] = iss_iso
        confs['insurance_issue_date'] = ic

    ist, isc = _extract_label_next_line(lines, (r'^(?:Insurance\s*Status|Policy\s*Status|Status)[:.\-]?\s*(.*)$',))
    if ist:
        fields['insurance_status'] = ist.title()
        confs['insurance_status'] = isc or 0.80

    return fields, confs, ''


def extract_model_agreement(lines: list[OCRLine]) -> tuple[dict, dict, str]:
    """Extract metadata and monetary summary from Model Agreement PDFs (read-only until user confirms)."""
    fields: dict[str, str] = {}
    confs: dict[str, float] = {}

    hname, hnc = _extract_label_next_line(
        lines,
        (r'^(?:Haji\s*Name|Pilgrim\s*Name|Full\s*Name|Applicant\s*Name)[:.\-]?\s*(.*)$',),
    )
    if hname:
        fields['haji_name'] = hname.title()
        confs['haji_name'] = hnc or 0.84

    reg_no, rnc = _extract_label_next_line(
        lines,
        (r'^(?:Registration\s*(?:No|Number|ID)|Haji\s*Reg(?:istration)?\s*(?:No|ID)|Serial\s*No)[:.\-]?\s*(.*)$',),
    )
    if reg_no:
        fields['registration_number'] = reg_no.strip().upper()
        confs['registration_number'] = rnc or 0.86

    agr_no, anc = _extract_label_next_line(
        lines,
        (r'^(?:Agreement\s*(?:No|Number)|Contract\s*No)[:.\-]?\s*(.*)$',),
    )
    if agr_no:
        agr_clean = re.sub(r'(?<=[A-Z])0(?=[A-Z])', 'O', agr_no.strip().upper())
        fields['agreement_number'] = agr_clean
        confs['agreement_number'] = anc or 0.87

    agr_date, adc = _extract_labeled_date(lines, (r'^(?:Agreement\s*Date|Date\s*of\s*Agreement)[:.\-]?\s*(.*)$',))
    if agr_date:
        fields['agreement_date'] = agr_date
        confs['agreement_date'] = adc

    pkg_name, pkc = _extract_label_next_line(lines, (r'^(?:Package\s*Name|Package)[:.\-]?\s*(.*)$',))
    if pkg_name:
        fields['package_name'] = pkg_name.strip()
        confs['package_name'] = pkc or 0.83

    dep_date, ddc = _extract_labeled_date(
        lines,
        (r'^(?:Departure\s*Date|Tentative\s*Departure\s*Date|Travel\s*Date)[:.\-]?\s*(.*)$',),
    )
    if dep_date:
        fields['departure_date'] = dep_date
        confs['departure_date'] = ddc

    pkg_amt, pac = _extract_label_next_line(
        lines,
        (r'^(?:Package\s*Amount|Total\s*Package\s*Amount|Agreement\s*Amount|Total\s*Amount)[:.\-]?\s*(.*)$',),
    )
    if pkg_amt:
        amt = _extract_amount_str(pkg_amt)
        if amt:
            fields['package_amount'] = amt
            confs['package_amount'] = pac or 0.84

    adv_amt, avc = _extract_label_next_line(
        lines,
        (r'^(?:Advance\s*Payment|Advance\s*Paid|Booking\s*Advance|Amount\s*Received)[:.\-]?\s*(.*)$',),
    )
    if adv_amt:
        amt = _extract_amount_str(adv_amt)
        if amt:
            fields['advance_payment'] = amt
            confs['advance_payment'] = avc or 0.82

    bal_amt, bvc = _extract_label_next_line(
        lines,
        (r'^(?:Remaining\s*Balance|Balance\s*Amount|Pending\s*Balance|Balance\s*Due)[:.\-]?\s*(.*)$',),
    )
    if bal_amt:
        amt = _extract_amount_str(bal_amt)
        if amt:
            fields['remaining_balance'] = amt
            confs['remaining_balance'] = bvc or 0.82

    # Terms and Conditions block capture
    terms_lines: list[str] = []
    capture_terms = False
    for ln in lines:
        txt = ln.text.strip()
        if re.match(r'^Terms\s*(?:&|and)\s*Conditions[:.\-]?', txt, re.I):
            capture_terms = True
            rest = re.sub(r'^Terms\s*(?:&|and)\s*Conditions[:.\-]?\s*', '', txt, flags=re.I).strip()
            if rest:
                terms_lines.append(rest)
            continue
        if capture_terms:
            if re.match(r'^(Authorized\s*Signature|Customer\s*Signature|Pilgrim\s*Signature)', txt, re.I):
                break
            terms_lines.append(txt)
            if len(' '.join(terms_lines)) > 1200:
                break
    if terms_lines:
        fields['terms_and_conditions'] = '\n'.join(terms_lines)[:1500]
        confs['terms_and_conditions'] = 0.78

    return fields, confs, ''
