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
        '%d %b %Y',
        '%d %B %Y',
        '%d/%m/%y',
        '%d-%m-%y',
    )
    for m in re.finditer(r'(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})', clean):
        token = m.group(1)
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
    """Identify identity document type from OCR text cues while respecting explicit upload slot."""
    joined = '\n'.join(ln.text for ln in lines).upper()
    if 'INCOME TAX DEPARTMENT' in joined or 'PERMANENT ACCOUNT NUMBER' in joined or re.search(r'\b[A-Z]{5}\d{4}[A-Z]\b', joined):
        return 'PAN_CARD'
    if 'P<' in joined or ('PASSPORT' in joined and ('REPUBLIC OF INDIA' in joined or 'DATE OF EXPIRY' in joined or 'GIVEN NAME' in joined)):
        return 'PASSPORT_FRONT'
    if 'UNIQUE IDENTIFICATION AUTHORITY' in joined or 'MERA AADHAAR' in joined or 'YEAR OF BIRTH' in joined:
        if 'ADDRESS' in joined or 'S/O' in joined or 'D/O' in joined or 'W/O' in joined:
            return 'AADHAAR_BACK'
        return 'AADHAAR_FRONT'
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
        (r'^Name\s+of\s+Mother[:.\-]?\s*(.*)$',),
    )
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
            confs['date_of_birth'] = ln.confidence or 0.84
            break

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
        confs['full_name'] = name_c
        if surname:
            fields['surname'] = surname
            confs['surname'] = name_c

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
