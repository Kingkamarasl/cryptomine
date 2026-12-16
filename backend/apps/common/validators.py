"""Input validators for values crossing the system boundary.

Validation lives here rather than in serializers so that the same rules apply
whether data arrives via REST, the Django admin, a Celery task or a management
command.
"""
import re
from decimal import Decimal

from django.core.exceptions import ValidationError

from .countries import ISO_COUNTRY_CODE_SET

EVM_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
BTC_ADDRESS_RE = re.compile(r"^(bc1|tb1|[13])[a-zA-HJ-NP-Z0-9]{25,62}$")
TRON_ADDRESS_RE = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")
SOL_ADDRESS_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
TX_HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$|^[1-9A-HJ-NP-Za-km-z]{40,128}$")
E164_PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")
ISO_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")

# Well-known checksum-poisoning and burn addresses. Sending user funds to any
# of these is unrecoverable, so they are rejected at input time.
BLOCKED_ADDRESSES = {
    "0x0000000000000000000000000000000000000000",
    "0x000000000000000000000000000000000000dEaD",
    "0xffffffffffffffffffffffffffffffffffffffff",
}


def validate_evm_address(value: str) -> None:
    if not EVM_ADDRESS_RE.match(value or ""):
        raise ValidationError("Not a valid EVM address (expected 0x followed by 40 hex characters).")
    if value.lower() in {a.lower() for a in BLOCKED_ADDRESSES}:
        raise ValidationError("This address is a known burn or null address and cannot receive funds.")


def validate_btc_address(value: str) -> None:
    if not BTC_ADDRESS_RE.match(value or ""):
        raise ValidationError("Not a valid Bitcoin address (expected legacy, P2SH or bech32).")


def validate_tron_address(value: str) -> None:
    if not TRON_ADDRESS_RE.match(value or ""):
        raise ValidationError("Not a valid Tron address (expected a base58 string starting with T).")


def validate_sol_address(value: str) -> None:
    if not SOL_ADDRESS_RE.match(value or ""):
        raise ValidationError("Not a valid Solana address (expected a base58 string).")


def validate_address_for_chain(address_type: str, value: str) -> None:
    validators = {
        "evm": validate_evm_address,
        "btc": validate_btc_address,
        "tron": validate_tron_address,
        "sol": validate_sol_address,
    }
    validator = validators.get((address_type or "").lower())
    if validator is None:
        raise ValidationError(f"Unsupported address type: {address_type!r}.")
    validator(value)


def validate_tx_hash(value: str) -> None:
    if not TX_HASH_RE.match(value or ""):
        raise ValidationError("Not a valid transaction hash.")


def validate_e164_phone(value: str) -> None:
    if not E164_PHONE_RE.match(value or ""):
        raise ValidationError("Phone number must be in E.164 format, e.g. +353851234567.")


def validate_iso_country(value: str) -> None:
    # Membership in the canonical ISO list, not just shape: any real country
    # worldwide is accepted (the platform is not EU-only), invented codes are not.
    if (value or "").strip().upper() not in ISO_COUNTRY_CODE_SET:
        raise ValidationError("Country must be an ISO 3166-1 alpha-2 code, e.g. IE, GB, US, JP, NG.")


def validate_positive_decimal(value) -> None:
    if value is None or Decimal(value) <= Decimal("0"):
        raise ValidationError("Amount must be greater than zero.")
