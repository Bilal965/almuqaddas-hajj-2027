"""Backfill normalized contact, HMAC-SHA256 hashes, and encrypted Aadhaar for existing Haji rows."""
from django.core.exceptions import ValidationError
from django.db import migrations
from hajis.validators import (
    compute_sensitive_hash,
    normalize_aadhaar,
    normalize_pan,
    normalize_passport,
    normalize_phone_number,
)
from platform_core.crypto import encrypt_secret


def _safe_norm_phone(raw, country):
    try:
        return normalize_phone_number(raw, default_country=country)
    except ValidationError:
        digits = ''.join(ch for ch in str(raw) if ch.isdigit())
        return f'+{digits}' if digits else ''


def _safe_norm_passport(raw, country):
    try:
        return normalize_passport(raw, country=country)
    except ValidationError:
        return ''.join(ch for ch in str(raw).upper() if ch.isalnum())


def _safe_norm_pan(raw):
    try:
        return normalize_pan(raw)
    except ValidationError:
        return ''.join(ch for ch in str(raw).upper() if ch.isalnum())


def _safe_norm_aadhaar(raw):
    try:
        return normalize_aadhaar(raw)
    except ValidationError:
        return ''.join(ch for ch in str(raw) if ch.isdigit())


def populate_haji_hashes(apps, schema_editor):
    db_alias = schema_editor.connection.alias
    Haji = apps.get_model('hajis', 'Haji')
    qs = Haji._base_manager.using(db_alias).all()
    for haji in qs:
        update_fields = []
        country = haji.country or 'India'
        if haji.contact_number:
            norm_contact = _safe_norm_phone(haji.contact_number, country)
            if norm_contact and haji.normalized_contact != norm_contact:
                haji.normalized_contact = norm_contact
                update_fields.append('normalized_contact')

        if haji.passport_number:
            norm_passport = _safe_norm_passport(haji.passport_number, country)
            if norm_passport:
                haji.passport_number = norm_passport
                haji.passport_hash = compute_sensitive_hash(norm_passport)
                update_fields.extend(['passport_number', 'passport_hash'])

        if haji.pan_number:
            norm_pan = _safe_norm_pan(haji.pan_number)
            if norm_pan:
                haji.pan_number = norm_pan
                haji.pan_hash = compute_sensitive_hash(norm_pan)
                update_fields.extend(['pan_number', 'pan_hash'])

        raw_aadhaar = (haji.aadhaar_number or '').strip()
        if raw_aadhaar and not raw_aadhaar.upper().startswith('X'):
            norm_aadhaar = _safe_norm_aadhaar(raw_aadhaar)
            if norm_aadhaar:
                haji.aadhaar_hash = compute_sensitive_hash(norm_aadhaar)
                haji.aadhaar_encrypted = encrypt_secret(norm_aadhaar)
                haji.aadhaar_last4 = norm_aadhaar[-4:]
                haji.aadhaar_number = (
                    ('X' * max(0, len(norm_aadhaar) - 4)) + haji.aadhaar_last4
                )
                update_fields.extend([
                    'aadhaar_hash',
                    'aadhaar_encrypted',
                    'aadhaar_last4',
                    'aadhaar_number',
                ])

        if update_fields:
            haji.save(using=db_alias, update_fields=list(dict.fromkeys(update_fields)))


class Migration(migrations.Migration):

    dependencies = [
        ('hajis', '0005_remove_haji_unique_active_haji_passport_and_more'),
    ]

    operations = [
        migrations.RunPython(populate_haji_hashes, migrations.RunPython.noop),
    ]
