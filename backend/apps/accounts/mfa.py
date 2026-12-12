"""TOTP and recovery-code services for account 2FA.

TOTP secrets are stored through EncryptedCharField. Recovery codes are stored only
as salted HMAC-SHA256 digests and are consumed atomically.
"""
import base64
import secrets
import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import BackupCode, TotpDevice, User

TOTP_DIGITS = 6
TOTP_INTERVAL = 30


class MfaError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _totp(secret: bytes) -> TOTP:
    return TOTP(secret, TOTP_DIGITS, hashes.SHA1(), TOTP_INTERVAL)


def _decode_secret(encoded: str) -> bytes:
    return base64.b32decode(encoded, casefold=True)


def generate_secret() -> tuple[str, str]:
    raw = secrets.token_bytes(20)
    encoded = base64.b32encode(raw).decode("ascii").rstrip("=")
    account = settings.PAGE_TITLE.lower().replace(" ", "-")
    otpauth = (
        f"otpauth://totp/{settings.PAGE_TITLE}:{account}"
        f"?secret={encoded}&issuer={settings.PAGE_TITLE}&digits={TOTP_DIGITS}&period={TOTP_INTERVAL}"
    )
    return encoded, otpauth


def begin_enrolment(user: User) -> tuple[TotpDevice, str, str]:
    """Create an unconfirmed device and return (device, secret, otpauth_uri)."""
    TotpDevice.objects.filter(user=user, confirmed_at__isnull=True).delete()
    secret, otpauth = generate_secret()
    device = TotpDevice.objects.create(user=user, name="Authenticator", secret_encrypted=secret)
    return device, secret, otpauth


def verify_totp(secret: str, code: str) -> bool:
    candidate = str(code).strip().replace(" ", "")
    if not candidate.isdigit() or len(candidate) != TOTP_DIGITS:
        return False
    try:
        _totp(_decode_secret(secret)).verify(candidate.encode("ascii"), time.time())
        return True
    except Exception:
        return False


def _recovery_hash(code: str) -> str:
    import hashlib
    import hmac

    value = code.upper().replace(" ", "").replace("-", "")
    return hmac.new(settings.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def confirm_enrolment(user: User, device_id: str, code: str) -> list[str]:
    """Confirm a TOTP device and return a one-time set of recovery codes."""
    with transaction.atomic():
        device = TotpDevice.objects.select_for_update().filter(
            user=user, pk=device_id, confirmed_at__isnull=True
        ).first()
        if device is None:
            raise MfaError("mfa_device_invalid", "The 2FA device is invalid or already confirmed.")
        if not verify_totp(device.secret_encrypted, code):
            raise MfaError("mfa_code_invalid", "The 2FA code is incorrect.")

        device.confirmed_at = timezone.now()
        device.is_primary = True
        device.save(update_fields=["confirmed_at", "is_primary", "updated_at"])

        TotpDevice.objects.filter(user=user, confirmed_at__isnull=False).exclude(pk=device.pk).update(is_primary=False)
        BackupCode.objects.filter(device=device).delete()
        plain_codes = []
        for _ in range(10):
            plain = secrets.token_hex(5).upper()
            formatted = f"{plain[:5]}-{plain[5:]}"
            plain_codes.append(formatted)
            BackupCode.objects.create(device=device, code_hash=_recovery_hash(formatted))

        user.mfa_enabled = True
        user.mfa_required = True
        user.save(update_fields=["mfa_enabled", "mfa_required", "updated_at"])

        from .services import apply_withdrawal_lock
        apply_withdrawal_lock(user, reason="2FA enabled")

    return plain_codes


def verify_login_factor(user: User, code: str) -> bool:
    """Verify TOTP or a backup code; backup codes are consumed once."""
    now = timezone.now()
    for device in TotpDevice.objects.filter(user=user, confirmed_at__isnull=False):
        if verify_totp(device.secret_encrypted, code):
            device.last_used_at = now
            device.use_count += 1
            device.save(update_fields=["last_used_at", "use_count", "updated_at"])
            return True

    candidate_hash = _recovery_hash(code)
    with transaction.atomic():
        backup = BackupCode.objects.select_for_update().filter(
            device__user=user, code_hash=candidate_hash, used_at__isnull=True
        ).first()
        if backup is None:
            return False
        backup.used_at = now
        backup.save(update_fields=["used_at", "updated_at"])
        backup.device.last_used_at = now
        backup.device.use_count += 1
        backup.device.save(update_fields=["last_used_at", "use_count", "updated_at"])
    return True


def disable_mfa(user: User, code: str) -> None:
    if not verify_login_factor(user, code):
        raise MfaError("mfa_code_invalid", "The 2FA code is incorrect.")
    TotpDevice.objects.filter(user=user).delete()
    user.mfa_enabled = False
    user.mfa_required = False
    user.save(update_fields=["mfa_enabled", "mfa_required", "updated_at"])
