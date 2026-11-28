"""Symmetric Fernet encryption for sensitive tenant database credentials at rest."""
import base64
import hashlib
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _get_fernet():
    configured = getattr(settings, 'TENANT_DB_ENCRYPTION_KEY', '').strip()
    if configured:
        key = configured.encode('utf-8')
    else:
        digest = hashlib.sha256(settings.SECRET_KEY.encode('utf-8')).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_secret(plaintext):
    if not plaintext:
        return ''
    return _get_fernet().encrypt(plaintext.encode('utf-8')).decode('utf-8')


def decrypt_secret(ciphertext):
    if not ciphertext:
        return ''
    try:
        return _get_fernet().decrypt(ciphertext.encode('utf-8')).decode('utf-8')
    except InvalidToken:
        return ''
