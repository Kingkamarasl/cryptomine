"""Fystack webhook signature verification.

Fystack signs the canonicalized JSON envelope with Ed25519 and sends the
signature hex-encoded in `x-webhook-signature`. Canonicalization is recursive
key sorting with compact separators - the same shape `JSON.stringify` produces
after the SDK sorts keys.
"""
from __future__ import annotations

import json
from binascii import Error as BinasciiError
from binascii import unhexlify

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

SIGNATURE_HEADER = "x-webhook-signature"
EVENT_HEADER = "x-webhook-event"


def canonicalize_payload(payload) -> bytes:
    """Deterministic JSON bytes for signature verification."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify_webhook_signature(payload, signature_hex: str, public_key_hex: str) -> tuple[bool, str]:
    """Return `(valid, error)`. Never raises for malformed input."""
    if not public_key_hex:
        return False, "Webhook public key is not configured."
    if not signature_hex:
        return False, "Missing signature header."

    try:
        public_key = Ed25519PublicKey.from_public_bytes(unhexlify(public_key_hex.strip()))
    except (BinasciiError, ValueError):
        return False, "Webhook public key is malformed."

    try:
        signature = unhexlify(signature_hex.strip())
    except (BinasciiError, ValueError):
        return False, "Signature is not valid hex."

    try:
        public_key.verify(signature, canonicalize_payload(payload))
    except InvalidSignature:
        return False, "Signature does not match the payload."

    return True, ""
