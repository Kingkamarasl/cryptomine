"""SMS delivery, pluggable by `settings.SMS_BACKEND`.

Phone verification is part of tier 1, which is what unlocks deposits. A real
deployment needs a provider with delivery receipts and per-country pricing; the
interface here is deliberately two methods so swapping Twilio for MessageBird or
Vonage touches nothing but this file and one setting.

The console backend exists so local development and the test suite never send
real messages. Production must set `SMS_BACKEND` explicitly - `send_sms` raises
rather than silently logging a code that a customer will never receive.
"""
import base64
import json
import logging
from importlib import import_module
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings

logger = logging.getLogger("apps.accounts.sms")


class SmsBackend:
    def send(self, to: str, body: str) -> dict:
        raise NotImplementedError

    def is_configured(self) -> bool:
        raise NotImplementedError


class ConsoleSmsBackend(SmsBackend):
    """Logs the message instead of sending it. Development and tests only."""

    def send(self, to: str, body: str) -> dict:
        logger.warning("SMS (console backend, NOT SENT) to=%s body=%s", to, body)
        return {"backend": "console", "to": to, "delivered": False}

    def is_configured(self) -> bool:
        return True


class DummySmsBackend(SmsBackend):
    """Accepts and discards. For the test suite, where we assert on the code
    stored in the database rather than on delivery."""

    sent: list[dict] = []

    def send(self, to: str, body: str) -> dict:
        record = {"backend": "dummy", "to": to, "body": body}
        DummySmsBackend.sent.append(record)
        return record

    def is_configured(self) -> bool:
        return True


class UnconfiguredSmsBackend(SmsBackend):
    """Fails loudly. Better than a customer waiting for a code that was never sent."""

    def send(self, to: str, body: str) -> dict:
        raise RuntimeError(
            "SMS_BACKEND is not configured for production use. Set SMS_BACKEND to a "
            "real provider before enabling phone verification."
        )

    def is_configured(self) -> bool:
        return False


def _provider_config():
    """The /cpanel-managed ProviderConfig row, or None during boot/migrations."""
    try:
        from apps.backoffice.models import ProviderConfig

        return ProviderConfig.get_solo()
    except Exception:  # noqa: BLE001
        return None


def _provider_credentials() -> tuple[str, str, str]:
    """(account_id, secret, sender) from ProviderConfig, env as fallback."""
    cfg = _provider_config()
    account_id = (cfg.sms_account_id if cfg else "") or getattr(settings, "TWILIO_ACCOUNT_SID", "") or getattr(settings, "VONAGE_API_KEY", "")
    secret = (cfg.sms_auth_secret if cfg else "") or getattr(settings, "TWILIO_AUTH_TOKEN", "") or getattr(settings, "VONAGE_API_SECRET", "")
    sender = (cfg.sms_from_number if cfg else "") or effective_sender_id()
    return account_id, secret, sender


class TwilioSmsBackend(SmsBackend):
    """Twilio Messages API. Credentials come from /cpanel ProviderConfig
    (ProviderConfig.sms_account_id / sms_auth_secret / sms_from_number),
    falling back to TWILIO_* server env settings."""

    def is_configured(self) -> bool:
        account_id, secret, sender = _provider_credentials()
        return bool(account_id and secret and sender)

    def send(self, to: str, body: str) -> dict:
        account_id, secret, sender = _provider_credentials()
        if not (account_id and secret and sender):
            raise RuntimeError("Twilio SMS is not configured. Set account SID, auth token and From number in /cpanel Settings.")
        data = urlencode({"To": to, "From": sender, "Body": body}).encode()
        request = Request(
            f"https://api.twilio.com/2010-04-01/Accounts/{account_id}/Messages.json",
            data=data,
            method="POST",
        )
        credentials = base64.b64encode(f"{account_id}:{secret}".encode()).decode()
        request.add_header("Authorization", f"Basic {credentials}")
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with urlopen(request, timeout=10) as response:  # noqa: S310 - fixed provider URL
                payload = json.loads(response.read().decode("utf-8", "replace"))
        except HTTPError as exc:
            raise RuntimeError(f"Twilio SMS failed (HTTP {exc.code}).") from exc
        except URLError as exc:
            raise RuntimeError("Twilio SMS failed (network error).") from exc
        return {"backend": "twilio", "delivered": True, "sid": payload.get("sid"), "status": payload.get("status")}


class VonageSmsBackend(SmsBackend):
    """Vonage SMS API. Credentials from /cpanel ProviderConfig
    (sms_account_id = API key, sms_auth_secret = API secret), falling back
    to VONAGE_* server env settings."""

    def is_configured(self) -> bool:
        account_id, secret, sender = _provider_credentials()
        return bool(account_id and secret and sender)

    def send(self, to: str, body: str) -> dict:
        account_id, secret, sender = _provider_credentials()
        if not (account_id and secret and sender):
            raise RuntimeError("Vonage SMS is not configured. Set API key, API secret and sender in /cpanel Settings.")
        payload_bytes = json.dumps(
            {"api_key": account_id, "api_secret": secret, "from": sender, "to": to.lstrip("+"), "text": body}
        ).encode()
        request = Request("https://rest.nexmo.com/sms/json", data=payload_bytes, method="POST")
        request.add_header("Content-Type", "application/json")
        try:
            with urlopen(request, timeout=10) as response:  # noqa: S310 - fixed provider URL
                payload = json.loads(response.read().decode("utf-8", "replace"))
        except HTTPError as exc:
            raise RuntimeError(f"Vonage SMS failed (HTTP {exc.code}).") from exc
        except URLError as exc:
            raise RuntimeError("Vonage SMS failed (network error).") from exc
        messages = payload.get("messages") or []
        first = messages[0] if messages else {}
        if str(first.get("status")) != "0":
            raise RuntimeError(f"Vonage SMS rejected: {first.get('error-text', 'unknown error')}")
        return {"backend": "vonage", "delivered": True, "message_id": first.get("message-id")}


_backend_instance: SmsBackend | None = None

_BACKEND_ALIASES = {
    "console": ConsoleSmsBackend,
    "dummy": DummySmsBackend,
    "unconfigured": UnconfiguredSmsBackend,
    "twilio": TwilioSmsBackend,
    "vonage": VonageSmsBackend,
}


def _load_backend(dotted: str, *, source: str) -> SmsBackend:
    module_path, _, class_name = dotted.rpartition(".")
    try:
        module = import_module(module_path)
        return getattr(module, class_name)()
    except (ImportError, AttributeError, ValueError):
        logger.error("Could not load SMS backend %r (%s); falling back to unconfigured.", dotted, source)
        return UnconfiguredSmsBackend()


def sms_backend_override() -> str:
    """Control-panel override (`sms.backend` PlatformSetting), blank = env."""
    from apps.common.platform_settings import get_platform_setting

    return str(get_platform_setting("sms.backend", "") or "").strip()


def _provider_choice() -> str:
    cfg = _provider_config()
    if cfg is not None and cfg.sms_provider and cfg.sms_provider != "env":
        return cfg.sms_provider
    return ""


def effective_backend_name() -> str:
    """Human-readable effective backend identifier for status displays."""
    provider = _provider_choice()
    if provider:
        return provider
    override = sms_backend_override()
    return override or getattr(settings, "SMS_BACKEND", "")


def effective_sender_id() -> str:
    cfg = _provider_config()
    if cfg is not None and cfg.sms_from_number.strip():
        return cfg.sms_from_number.strip()
    from apps.common.platform_settings import get_platform_setting

    override = str(get_platform_setting("sms.sender_id", "") or "").strip()
    return override or getattr(settings, "SMS_SENDER_ID", "")


def get_backend() -> SmsBackend:
    global _backend_instance
    # Resolution order: /cpanel provider form (ProviderConfig) >
    # PlatformSetting sms.backend > server env. Panel choices resolve per
    # send (changes apply without restart); the env backend is a singleton.
    provider = _provider_choice()
    if provider:
        if provider in _BACKEND_ALIASES:
            return _BACKEND_ALIASES[provider]()
        return _load_backend(provider, source="control panel")
    override = sms_backend_override()
    if override:
        if override in _BACKEND_ALIASES:
            return _BACKEND_ALIASES[override]()
        return _load_backend(override, source="control panel")
    if _backend_instance is None:
        _backend_instance = _load_backend(getattr(settings, "SMS_BACKEND", ""), source="server env")
    return _backend_instance


def reset_backend() -> None:
    """Clear the cached backend so a `SMS_BACKEND` override takes effect.

    Also clears the dummy backend's capture list, otherwise messages from an
    earlier test leak into a later assertion.
    """
    global _backend_instance
    _backend_instance = None
    DummySmsBackend.sent.clear()


def send_sms(to: str, body: str) -> dict:
    return get_backend().send(to, body)


def sms_verification_body(code: str, ttl_minutes: int) -> str:
    return (
        f"{effective_sender_id()}: your verification code is {code}. "
        f"It expires in {ttl_minutes} minutes. Never share it - staff will never ask for it."
    )
