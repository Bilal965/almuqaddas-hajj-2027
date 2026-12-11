"""Normalization, country-aware format validation, and HMAC-SHA256 lookup hashing for Haji fields."""
import hashlib
import hmac
import re
from django.conf import settings
from django.core.exceptions import ValidationError

DUPLICATE_CONTACT_MSG = 'This contact number is already registered with another Haji. Please check the existing records.'
DUPLICATE_PAN_MSG = 'This PAN number is already registered. Duplicate PAN numbers are not allowed.'
DUPLICATE_AADHAAR_MSG = 'This Aadhaar number is already registered. Duplicate Aadhaar numbers are not allowed.'
DUPLICATE_PASSPORT_MSG = 'This passport number is already registered. Please verify the passport details.'


def compute_sensitive_hash(normalized_value):
    """Deterministic HMAC-SHA256 lookup token so raw Aadhaar/PAN/Passport need not be indexed in plaintext."""
    if not normalized_value:
        return ''
    key = hashlib.sha256(f'haji-id-hash:{settings.SECRET_KEY}'.encode('utf-8')).digest()
    return hmac.new(key, normalized_value.encode('utf-8'), hashlib.sha256).hexdigest()


def normalize_phone_number(raw_phone, default_country='India'):
    """
    Standardize phone numbers into E.164-like international format (+<country_code><number>)
    without conflating different international numbers.
    """
    raw = (raw_phone or '').strip()
    if not raw:
        raise ValidationError('Contact number is required.')

    # Remove spaces, hyphens, parentheses, dots
    cleaned = re.sub(r'[\s\-\.\(\)]', '', raw)
    if cleaned.startswith('00'):
        cleaned = '+' + cleaned[2:]

    if cleaned.startswith('+'):
        digits = cleaned[1:]
        if not digits.isdigit() or not (8 <= len(digits) <= 15) or digits.startswith('0'):
            raise ValidationError('Enter a valid international phone number (e.g. +91 9876543210).')
        return f'+{digits}'

    if not cleaned.isdigit():
        raise ValidationError('Phone number may contain only digits, spaces, hyphens, and leading + country code.')

    country_lower = (default_country or 'India').strip().lower()
    if country_lower in ('india', 'in'):
        # 10-digit Indian mobile or 0-prefixed 11-digit or 91-prefixed 12-digit
        if len(cleaned) == 10 and cleaned[0] in '6789':
            return f'+91{cleaned}'
        if len(cleaned) == 10:
            return f'+91{cleaned}'
        if len(cleaned) == 11 and cleaned.startswith('0'):
            return f'+91{cleaned[1:]}'
        if len(cleaned) == 12 and cleaned.startswith('91'):
            return f'+{cleaned}'
        if 8 <= len(cleaned) <= 15:
            raise ValidationError('For non-Indian numbers, please include the "+" country code (e.g. +1..., +44...).')
        raise ValidationError('Indian mobile number must be 10 digits or include +91 country code.')

    # Non-India default country: require explicit country code or standard 8-15 digits
    if len(cleaned) == 10 and country_lower in ('usa', 'united states', 'canada', 'us', 'ca'):
        return f'+1{cleaned}'
    if 8 <= len(cleaned) <= 15:
        return f'+{cleaned}'
    raise ValidationError('Enter a valid phone number with country code (8 to 15 digits).')


def normalize_pan(raw_pan):
    cleaned = re.sub(r'\s+', '', (raw_pan or '')).upper()
    if not cleaned:
        raise ValidationError('PAN number is required.')
    if not re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', cleaned):
        raise ValidationError('Invalid PAN format. Expected 10 characters like ABCDE1234F.')
    return cleaned


def normalize_aadhaar(raw_aadhaar):
    cleaned = re.sub(r'[\s\-]+', '', (raw_aadhaar or ''))
    if not cleaned:
        raise ValidationError('Aadhaar number is required.')
    if not cleaned.isdigit() or len(cleaned) != 12:
        raise ValidationError('Aadhaar number must be exactly 12 digits.')
    return cleaned


OLD_INDIAN_PASSPORT_REGEX = r'^[A-Z][0-9]{7}$'
NEW_INDIAN_PASSPORT_REGEX = r'^[A-Z]{2}[0-9]{6}$'


def get_passport_validation_config(settings_obj=None):
    """Load tenant Passport Validation Settings with safe defaults supporting both Old and New Indian formats."""
    cfg = settings_obj
    if cfg is None:
        try:
            from accounts.models import CompanySettings
            cfg = CompanySettings.get_solo()
        except Exception:
            cfg = None

    strict = bool(getattr(cfg, 'passport_strict_validation', True))
    allow_old = bool(getattr(cfg, 'passport_allow_old_format', True))
    allow_new = bool(getattr(cfg, 'passport_allow_new_format', True))
    raw_custom = (getattr(cfg, 'passport_custom_patterns', '') or '').strip()
    custom_patterns = [p.strip() for p in raw_custom.split(',') if p.strip()]
    return {
        'strict': strict,
        'allow_old': allow_old,
        'allow_new': allow_new,
        'custom_patterns': custom_patterns,
    }


def _compile_accepted_indian_patterns(cfg):
    patterns = []
    descriptions = []
    if cfg['allow_old']:
        patterns.append(OLD_INDIAN_PASSPORT_REGEX)
        descriptions.append('Old (1 letter + 7 digits, e.g. V2792612)')
    if cfg['allow_new']:
        patterns.append(NEW_INDIAN_PASSPORT_REGEX)
        descriptions.append('New (2 letters + 6 digits, e.g. VA792612)')
    for raw_pat in cfg['custom_patterns']:
        try:
            re.compile(raw_pat, re.IGNORECASE)
            patterns.append(raw_pat)
            descriptions.append(f'Custom ({raw_pat})')
        except re.error:
            continue
    return patterns, descriptions


def get_passport_frontend_rules(settings_obj=None):
    """Return JSON-serializable validation config derived from backend CompanySettings for frontend JS."""
    cfg = get_passport_validation_config(settings_obj)
    if not cfg['strict']:
        return {
            'strict': False,
            'patterns': [r'^[A-Z0-9]{6,15}$'],
            'error_message': 'Passport number must be 6 to 15 alphanumeric characters.',
        }
    patterns, descriptions = _compile_accepted_indian_patterns(cfg)
    if not patterns:
        return {
            'strict': True,
            'patterns': [],
            'error_message': 'No Indian passport formats are enabled in Company Settings.',
        }
    return {
        'strict': True,
        'patterns': patterns,
        'error_message': f'Invalid Indian Passport format. Accepted formats: {", ".join(descriptions)}.',
    }


def normalize_passport(raw_passport, country='India', settings_obj=None):
    """Normalize, strip spaces, uppercase, and validate passport numbers using tenant settings."""
    cleaned = re.sub(r'\s+', '', (raw_passport or '')).upper()
    if not cleaned:
        raise ValidationError('Passport number is required.')

    cfg = get_passport_validation_config(settings_obj)
    c = (country or 'India').strip().lower()

    if c in ('', 'india', 'in'):
        if not cfg['strict']:
            if not re.match(r'^[A-Z0-9]{6,15}$', cleaned):
                raise ValidationError('Passport number must be 6 to 15 alphanumeric characters.')
            return cleaned

        patterns, descriptions = _compile_accepted_indian_patterns(cfg)
        if not patterns:
            raise ValidationError('No Indian passport formats are enabled in Passport Validation Settings.')
        for pat in patterns:
            if re.match(pat, cleaned, flags=re.IGNORECASE):
                return cleaned
        raise ValidationError(
            f'Invalid Indian Passport format. Accepted formats: {", ".join(descriptions)}.'
        )

    # International passports: accept standard 6-15 alphanumeric or any configured custom pattern
    if re.match(r'^[A-Z0-9]{6,15}$', cleaned):
        return cleaned
    for raw_pat in cfg['custom_patterns']:
        try:
            if re.match(raw_pat, cleaned, flags=re.IGNORECASE):
                return cleaned
        except re.error:
            continue
    raise ValidationError('Passport number must be 6 to 15 alphanumeric characters.')
