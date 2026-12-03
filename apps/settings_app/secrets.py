"""Encryption at rest for provider credentials; master key never goes in PostgreSQL."""
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def _cipher():
    key = getattr(settings, 'FIELD_ENCRYPTION_KEY', '')
    if not key:
        raise ImproperlyConfigured('Set FIELD_ENCRYPTION_KEY in .env before storing or using provider secrets.')
    try:
        return Fernet(key.encode('ascii'))
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured('FIELD_ENCRYPTION_KEY must be a valid Fernet key.') from exc


def encrypt_secret(value):
    return _cipher().encrypt(value.encode('utf-8')).decode('ascii')


def decrypt_secret(value):
    if not value:
        return ''
    try:
        return _cipher().decrypt(value.encode('ascii')).decode('utf-8')
    except InvalidToken as exc:
        raise ImproperlyConfigured('Stored credential cannot be decrypted with the current FIELD_ENCRYPTION_KEY.') from exc
