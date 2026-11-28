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


def normalize_passport(raw_passport, country='India'):
    cleaned = re.sub(r'\s+', '', (raw_passport or '')).upper()
    if not cleaned:
        raise ValidationError('Passport number is required.')
    c = (country or 'India').strip().lower()
    if c in ('india', 'in'):
        if not re.match(r'^[A-Z][0-9]{7}$', cleaned):
            raise ValidationError('Invalid Indian Passport format. Expected 1 letter followed by 7 digits (e.g. Z1234567).')
    else:
        if not re.match(r'^[A-Z0-9]{6,15}$', cleaned):
            raise ValidationError('Passport number must be 6 to 15 alphanumeric characters.')
    return cleaned
