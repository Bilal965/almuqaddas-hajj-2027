"""ICAO 9303 TD3 (2-line 44-char) Passport Machine-Readable Zone (MRZ) parser."""
import datetime
import re

COUNTRY_ALPHA3_MAP = {
    'IND': 'India',
    'SAU': 'Saudi Arabia',
    'ARE': 'United Arab Emirates',
    'PAK': 'Pakistan',
    'BGD': 'Bangladesh',
    'USA': 'USA',
    'GBR': 'United Kingdom',
    'CAN': 'Canada',
    'AUS': 'Australia',
    'MYS': 'Malaysia',
    'IDN': 'Indonesia',
    'TUR': 'Turkey',
    'EGY': 'Egypt',
    'QAT': 'Qatar',
    'KWT': 'Kuwait',
    'OMN': 'Oman',
    'BHR': 'Bahrain',
    'SGP': 'Singapore',
}

DIGIT_CORRECTIONS = str.maketrans({'O': '0', 'Q': '0', 'D': '0', 'I': '1', 'L': '1', 'Z': '2', 'S': '5', 'B': '8', 'G': '6'})


def _icao_check_digit(value: str) -> int:
    weights = (7, 3, 1)
    total = 0
    for idx, ch in enumerate(value):
        if ch == '<':
            val = 0
        elif ch.isdigit():
            val = int(ch)
        elif 'A' <= ch <= 'Z':
            val = ord(ch) - ord('A') + 10
        else:
            val = 0
        total += val * weights[idx % 3]
    return total % 10


def _verify_digit(field_str: str, expected_ch: str) -> bool:
    exp = expected_ch.translate(DIGIT_CORRECTIONS)
    if not exp.isdigit():
        return False
    return _icao_check_digit(field_str) == int(exp)


def _mrz_date_to_iso(yymmdd: str, is_expiry: bool = False) -> str | None:
    cleaned = yymmdd.translate(DIGIT_CORRECTIONS)
    if not re.match(r'^\d{6}$', cleaned):
        return None
    yy = int(cleaned[0:2])
    mm = int(cleaned[2:4])
    dd = int(cleaned[4:6])
    current_yy = datetime.date.today().year % 100
    if is_expiry:
        year = 2000 + yy if yy <= 65 else 1900 + yy
    else:
        year = 2000 + yy if yy <= current_yy else 1900 + yy
    try:
        return datetime.date(year, mm, dd).isoformat()
    except ValueError:
        return None


def _normalize_mrz_line(text: str) -> str:
    s = re.sub(r'\s+', '', (text or '').upper())
    s = s.replace('«', '<').replace('‹', '<').replace('>', '<')
    s = re.sub(r'[^A-Z0-9<]', '', s)
    return s


def parse_td3_mrz(lines_text: list[str]) -> dict:
    """
    Scan OCR lines for an ICAO TD3 2-line passport MRZ block.
    Returns dict of extracted fields + confidence dictionary, or empty dict if not found.
    """
    candidates = [_normalize_mrz_line(t) for t in lines_text if '<' in (t or '') or (t or '').upper().startswith('P<')]
    if not candidates:
        return {}

    line1 = ''
    line2 = ''
    for idx, cand in enumerate(candidates):
        if cand.startswith('P') and '<<' in cand and len(cand) >= 24:
            line1 = cand.ljust(44, '<')[:44]
            if idx + 1 < len(candidates) and len(candidates[idx + 1]) >= 28:
                line2 = candidates[idx + 1].ljust(44, '<')[:44]
                break

    # Fallback: identify line2 by numeric DOB/Sex/Expiry pattern (6 digits + check + M/F/< + 6 digits)
    if not line2:
        for idx, cand in enumerate(candidates):
            if re.search(r'\d{7}[MF<]\d{7}', cand.translate(DIGIT_CORRECTIONS)) or (len(cand) >= 32 and cand.count('<') >= 3):
                if not cand.startswith('P<'):
                    line2 = cand.ljust(44, '<')[:44]
                    if idx > 0 and '<<' in candidates[idx - 1]:
                        line1 = candidates[idx - 1].ljust(44, '<')[:44]
                    break

    if not line1 and not line2:
        return {}

    fields: dict[str, str] = {}
    confidences: dict[str, float] = {}

    if line1:
        doc_code = line1[0:2].replace('<', '').strip()
        if doc_code:
            fields['passport_type'] = 'P (Ordinary)' if doc_code == 'P' else doc_code
            confidences['passport_type'] = 0.90
        issuing_code = line1[2:5].replace('<', '')
        name_zone = line1[5:]
        if '<<' in name_zone:
            raw_surname, raw_given = name_zone.split('<<', 1)
        else:
            raw_surname, raw_given = name_zone, ''
        surname = re.sub(r'<+', ' ', raw_surname).strip().title()
        given_name = re.sub(r'<+', ' ', raw_given).strip().title()
        if surname:
            fields['surname'] = surname
            confidences['surname'] = 0.91
        if given_name:
            fields['given_name'] = given_name
            fields['full_name'] = given_name
            confidences['given_name'] = 0.91
            confidences['full_name'] = 0.91
        if given_name or surname:
            fields['passport_holder_name'] = ' '.join(p for p in (given_name, surname) if p).strip()
            confidences['passport_holder_name'] = 0.91
        if issuing_code in COUNTRY_ALPHA3_MAP:
            fields['nationality'] = COUNTRY_ALPHA3_MAP[issuing_code]
            confidences['nationality'] = 0.92
            if issuing_code == 'IND':
                fields['passport_issuing_authority'] = 'Republic of India'
                confidences['passport_issuing_authority'] = 0.85

    if line2 and len(line2) >= 28:
        raw_pp = line2[0:9]
        pp_num = raw_pp.replace('<', '').strip()
        pp_chk = line2[9:10]
        pp_valid = _verify_digit(raw_pp, pp_chk)
        if pp_num and len(pp_num) >= 6:
            fields['passport_number'] = pp_num
            confidences['passport_number'] = 0.97 if pp_valid else 0.82

        nat_code = line2[10:13].replace('<', '')
        if nat_code in COUNTRY_ALPHA3_MAP:
            fields['nationality'] = COUNTRY_ALPHA3_MAP[nat_code]
            confidences['nationality'] = 0.94

        raw_dob = line2[13:19]
        dob_chk = line2[19:20]
        dob_iso = _mrz_date_to_iso(raw_dob, is_expiry=False)
        if dob_iso:
            fields['date_of_birth'] = dob_iso
            confidences['date_of_birth'] = 0.96 if _verify_digit(raw_dob, dob_chk) else 0.80

        sex_ch = line2[20:21]
        if sex_ch == 'M':
            fields['gender'] = 'Male'
            confidences['gender'] = 0.95
        elif sex_ch == 'F':
            fields['gender'] = 'Female'
            confidences['gender'] = 0.95

        raw_exp = line2[21:27]
        exp_chk = line2[27:28]
        exp_iso = _mrz_date_to_iso(raw_exp, is_expiry=True)
        if exp_iso:
            fields['passport_expiry_date'] = exp_iso
            confidences['passport_expiry_date'] = 0.96 if _verify_digit(raw_exp, exp_chk) else 0.80

    return {'fields': fields, 'confidences': confidences}
