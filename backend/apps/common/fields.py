"""Money, hashrate and power fields.

Two rules that are worth repeating because breaking them is unrecoverable:

1. Never use `FloatField` for money. Floats cannot represent 0.1 exactly, and
   rounding drift accumulates across millions of ledger lines.
2. Crypto amounts use NUMERIC(38,18) so that an 18-decimal ERC-20 token and a
   satoshi-level BTC amount both round-trip without loss.

Amounts are always stored as a bare decimal paired with an explicit asset
reference on the same row. There is no implicit "the asset is obvious".
"""
from decimal import Decimal

from django.core.exceptions import ImproperlyConfigured
from django.core.validators import MinValueValidator
from django.db import models

CRYPTO_MAX_DIGITS = 38
CRYPTO_DECIMAL_PLACES = 18

FIAT_MAX_DIGITS = 24
FIAT_DECIMAL_PLACES = 8

HASHRATE_MAX_DIGITS = 28
HASHRATE_DECIMAL_PLACES = 6

# Basis points are integers: 250 == 2.50%. Storing percentages as floats invites
# the same rounding drift as storing money as floats.
BPS_MAX_DIGITS = 9
BPS_DECIMAL_PLACES = 0

ZERO = Decimal("0")
SATOSHI = Decimal("0.00000001")


class CryptoAmountField(models.DecimalField):
    """Signed crypto amount at full token precision."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", CRYPTO_MAX_DIGITS)
        kwargs.setdefault("decimal_places", CRYPTO_DECIMAL_PLACES)
        kwargs.setdefault("default", ZERO)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "apps.common.fields.CryptoAmountField", args, kwargs


class UnsignedCryptoAmountField(CryptoAmountField):
    """Non-negative crypto amount, for balances and withdrawals."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("validators", [MinValueValidator(ZERO)])
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "apps.common.fields.UnsignedCryptoAmountField", args, kwargs


class FiatAmountField(models.DecimalField):
    """Fiat valuation at 8dp. Used for EUR thresholds, never for settlement."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", FIAT_MAX_DIGITS)
        kwargs.setdefault("decimal_places", FIAT_DECIMAL_PLACES)
        kwargs.setdefault("default", ZERO)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "apps.common.fields.FiatAmountField", args, kwargs


class HashrateField(models.DecimalField):
    """Hashrate in TH/s (terahashes per second)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", HASHRATE_MAX_DIGITS)
        kwargs.setdefault("decimal_places", HASHRATE_DECIMAL_PLACES)
        kwargs.setdefault("default", ZERO)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "apps.common.fields.HashrateField", args, kwargs


class PowerField(models.DecimalField):
    """Power draw in watts."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", 12)
        kwargs.setdefault("decimal_places", 2)
        kwargs.setdefault("default", ZERO)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "apps.common.fields.PowerField", args, kwargs


class EfficiencyField(models.DecimalField):
    """Miner efficiency in joules per terahash (J/TH). Lower is better."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", 12)
        kwargs.setdefault("decimal_places", 4)
        kwargs.setdefault("default", ZERO)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "apps.common.fields.EfficiencyField", args, kwargs


class BasisPointField(models.PositiveIntegerField):
    """Fee or discount in basis points. 250 == 2.50%."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("default", 0)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "apps.common.fields.BasisPointField", args, kwargs


class EncryptedCharField(models.TextField):
    """Application-level authenticated encryption for sensitive identifiers.

    Values are Fernet-encrypted before leaving Django and decrypted in memory only
    when the Python value is read. An explicit key is required outside test/dev
    settings; this prevents accidental plaintext persistence in production.
    """

    prefix = "fernet:v1:"

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("blank", True)
        kwargs.setdefault("default", "")
        super().__init__(*args, **kwargs)

    def _fernet(self):
        from cryptography.fernet import Fernet
        from django.conf import settings

        key = getattr(settings, "FIELD_ENCRYPTION_KEY", "")
        if not key:
            raise ImproperlyConfigured("FIELD_ENCRYPTION_KEY is required for EncryptedCharField.")
        try:
            return Fernet(key.encode() if isinstance(key, str) else key)
        except Exception as exc:
            raise ImproperlyConfigured("FIELD_ENCRYPTION_KEY must be a valid Fernet URL-safe base64 key.") from exc

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value in (None, ""):
            return value
        if isinstance(value, str) and value.startswith(self.prefix):
            return value
        from django.conf import settings
        if not getattr(settings, "FIELD_ENCRYPTION_KEY", ""):
            if getattr(settings, "DEBUG", False) or getattr(settings, "IS_TESTING", False):
                return value
            raise ImproperlyConfigured("FIELD_ENCRYPTION_KEY is required in production.")
        encrypted = self._fernet().encrypt(str(value).encode("utf-8")).decode("ascii")
        return f"{self.prefix}{encrypted}"

    def from_db_value(self, value, expression, connection):
        return self.to_python(value)

    def to_python(self, value):
        if value in (None, ""):
            return value
        if not isinstance(value, str) or not value.startswith(self.prefix):
            return value
        from django.conf import settings
        if not getattr(settings, "FIELD_ENCRYPTION_KEY", ""):
            if getattr(settings, "DEBUG", False) or getattr(settings, "IS_TESTING", False):
                return "" if getattr(settings, "IS_TESTING", False) else value
        try:
            payload = value[len(self.prefix):]
            return self._fernet().decrypt(payload.encode("ascii")).decode("utf-8")
        except Exception:
            return "" if getattr(settings, "DEBUG", False) or getattr(settings, "IS_TESTING", False) else value

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "apps.common.fields.EncryptedCharField", args, kwargs


def bps_to_decimal(bps: int | Decimal) -> Decimal:
    """250 -> Decimal('0.0250')."""
    return (Decimal(bps) / Decimal(10_000)).quantize(Decimal("0.00000001"))


def apply_bps(amount: Decimal, bps: int | Decimal) -> Decimal:
    """Return `amount * bps/10000`, rounded half-up to 18dp."""
    from decimal import ROUND_HALF_UP

    return (Decimal(amount) * bps_to_decimal(bps)).quantize(
        Decimal("0." + "0" * CRYPTO_DECIMAL_PLACES), rounding=ROUND_HALF_UP
    )
