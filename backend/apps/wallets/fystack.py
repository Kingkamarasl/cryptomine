"""Minimal client for the Fystack custody API.

Only the calls this platform actually makes are implemented. The client is
deliberately small: it signs, retries transient failures, records every attempt
in `CustodyApiCall`, and raises typed errors. Business rules live in services,
not here.

Signing follows the published contract:

    canonical = method=METHOD&path=/api/v1/...&timestamp=SECONDS&body=EXACT_BYTES
    ACCESS-SIGN = base64(hex(HMAC-SHA256(secret, canonical)))

The body is serialized once and the same bytes are signed and transmitted. The
path used for signing is the decoded URL path *without* the query string, which
is what Fystack verifies.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from urllib.parse import urlencode, urlparse

import httpx
from django.conf import settings

from .models import CustodyApiCall

logger = logging.getLogger("apps.wallets.fystack")


def effective_fystack_config() -> dict:
    """Server-env FYSTACK settings overlaid with /cpanel ProviderConfig.

    Panel values (managed in the control panel, secrets encrypted at rest)
    win when set; blank panel fields fall back to env. This is the single
    read path for custody configuration across client, services, webhook
    verification and reconciliation.
    """
    merged = dict(settings.FYSTACK)
    try:
        from apps.backoffice.models import ProviderConfig

        cfg = ProviderConfig.get_solo()
    except Exception:  # noqa: BLE001 - table may not exist during migrations/boot
        return merged
    if cfg.fystack_base_url.strip():
        merged["BASE_URL"] = cfg.fystack_base_url.strip().rstrip("/")
    if cfg.fystack_api_key:
        merged["API_KEY"] = cfg.fystack_api_key
    if cfg.fystack_api_secret:
        merged["API_SECRET"] = cfg.fystack_api_secret
    if cfg.fystack_webhook_public_key.strip():
        merged["WEBHOOK_PUBLIC_KEY"] = cfg.fystack_webhook_public_key.strip()
    if cfg.fystack_treasury_wallet_id.strip():
        merged["TREASURY_WALLET_ID"] = cfg.fystack_treasury_wallet_id.strip()
    if cfg.fystack_sweep_task_id.strip():
        merged["SWEEP_TASK_ID"] = cfg.fystack_sweep_task_id.strip()
    if cfg.fystack_user_wallet_type.strip():
        merged["USER_WALLET_TYPE"] = cfg.fystack_user_wallet_type.strip()
    return merged


class FystackError(RuntimeError):
    """Base class for custody-provider failures."""


class FystackNotConfigured(FystackError):
    """API credentials are absent; the caller must surface a 503, not retry."""


class FystackUnavailable(FystackError):
    """The provider could not be reached after every retry."""


class FystackAPIError(FystackError):
    """The provider answered with a non-2xx response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        payload: dict | None = None,
        request_id: str = "",
    ):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload or {}
        self.request_id = request_id


def build_signature(api_secret: str, method: str, path: str, timestamp: str, body: str = "") -> str:
    """Return the `ACCESS-SIGN` value for one request.

    Exposed separately so tests can pin the exact canonical form without
    reaching into the client's internals.
    """
    canonical = f"method={method.upper()}&path={path}&timestamp={timestamp}&body={body}"
    hex_digest = hmac.new(api_secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    return base64.b64encode(hex_digest.encode()).decode()


def _truncate(value, *, depth: int = 0):
    """Bound an audit payload so a huge provider response cannot bloat a row."""
    if depth > 3:
        return "..."
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, dict):
        return {str(key)[:80]: _truncate(item, depth=depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_truncate(item, depth=depth + 1) for item in value[:25]]
    return value


class FystackClient:
    """Signed HTTP client with retry and audit logging."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        api_secret: str | None = None,
        max_retries: int | None = None,
        http: httpx.Client | None = None,
    ):
        config = effective_fystack_config()
        self.base_url = (base_url or config["BASE_URL"]).rstrip("/")
        self.api_key = api_key if api_key is not None else config["API_KEY"]
        self.api_secret = api_secret if api_secret is not None else config["API_SECRET"]
        self.max_retries = int(config.get("MAX_RETRIES", 5) if max_retries is None else max_retries)
        self.read_timeout = float(config.get("TIMEOUT_READS", 15.0))
        self.signing_timeout = float(config.get("TIMEOUT_SIGNING", 60.0))
        self._base_path = urlparse(self.base_url).path.rstrip("/")
        self._http = http

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def _require_credentials(self) -> None:
        if not self.configured:
            raise FystackNotConfigured("Fystack API credentials are not configured.")

    def _send(self, method: str, url: str, headers: dict, body: str, timeout: float) -> httpx.Response:
        if self._http is not None:
            return self._http.request(method, url, headers=headers, content=body.encode("utf-8"), timeout=timeout)
        return httpx.request(method, url, headers=headers, content=body.encode("utf-8"), timeout=timeout)

    def request(
        self,
        method: str,
        endpoint: str,
        *,
        payload: dict | None = None,
        idempotency_key: str = "",
        timeout: float | None = None,
        is_signing_call: bool = False,
        wallet=None,
        initiated_by=None,
        retries: int | None = None,
    ) -> dict:
        """Perform one signed API call and return the decoded JSON response."""
        self._require_credentials()

        method = method.upper()
        path = "/" + endpoint.lstrip("/")
        query_index = path.find("?")
        canonical_path = path if query_index == -1 else path[:query_index]
        url = self.base_url + path
        body = "" if payload is None else json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        timeout = timeout if timeout is not None else (self.signing_timeout if is_signing_call else self.read_timeout)
        attempts = (self.max_retries if retries is None else retries) + 1

        last_error: Exception | None = None
        for attempt in range(attempts):
            timestamp = str(int(time.time()))
            headers = {
                "ACCESS-API-KEY": self.api_key,
                "ACCESS-TIMESTAMP": timestamp,
                "ACCESS-SIGN": build_signature(self.api_secret, method, self._base_path + canonical_path, timestamp, body),
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            if idempotency_key:
                headers["X-Idempotency-Key"] = idempotency_key

            started = time.monotonic()
            try:
                response = self._send(method, url, headers, body, timeout)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < attempts - 1:
                    time.sleep(min(2**attempt, 8))
                    continue
                self._audit(
                    method=method,
                    path=self._base_path + canonical_path,
                    status_code=None,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    succeeded=False,
                    is_signing_call=is_signing_call,
                    error_detail=str(exc)[:1000],
                    wallet=wallet,
                    initiated_by=initiated_by,
                )
                raise FystackUnavailable(f"Fystack request failed: {exc}") from exc

            latency_ms = int((time.monotonic() - started) * 1000)
            request_id = response.headers.get("x-request-id", "")
            try:
                decoded = response.json()
            except ValueError:
                decoded = {"raw": response.text[:1000]}

            transient = response.status_code == 429 or response.status_code >= 500
            if transient and attempt < attempts - 1:
                time.sleep(min(2**attempt, 8))
                continue

            succeeded = 200 <= response.status_code < 300
            self._audit(
                method=method,
                path=self._base_path + canonical_path,
                status_code=response.status_code,
                latency_ms=latency_ms,
                succeeded=succeeded,
                is_signing_call=is_signing_call,
                error_detail="" if succeeded else str(decoded)[:1000],
                response_snippet=_truncate(decoded),
                request_id=request_id,
                wallet=wallet,
                initiated_by=initiated_by,
            )

            if not succeeded:
                message = ""
                if isinstance(decoded, dict):
                    message = str(decoded.get("message") or decoded.get("error") or "")
                raise FystackAPIError(
                    f"Fystack returned HTTP {response.status_code}: {message or 'request failed'}",
                    status_code=response.status_code,
                    payload=decoded if isinstance(decoded, dict) else {"raw": decoded},
                    request_id=request_id,
                )

            return decoded if isinstance(decoded, dict) else {"data": decoded}

        raise FystackUnavailable(f"Fystack request failed: {last_error}")  # pragma: no cover - loop always returns/raises

    def _audit(
        self,
        *,
        method: str,
        path: str,
        status_code: int | None,
        latency_ms: int,
        succeeded: bool,
        is_signing_call: bool,
        error_detail: str = "",
        response_snippet=None,
        request_id: str = "",
        wallet=None,
        initiated_by=None,
    ) -> None:
        # Auditing must never turn a successful transfer into a failed one.
        try:
            CustodyApiCall.objects.create(
                method=method,
                endpoint=path[:255],
                status_code=status_code,
                latency_ms=latency_ms,
                succeeded=succeeded,
                is_signing_call=is_signing_call,
                error_detail=error_detail,
                response_snippet=response_snippet or {},
                request_id=request_id[:64],
                wallet=wallet,
                initiated_by=initiated_by,
            )
        except Exception:  # pragma: no cover - audit best effort
            logger.exception("custody_api_audit_failed")

    @staticmethod
    def _unwrap(response: dict):
        if isinstance(response, dict) and response.get("success") is True and "data" in response:
            return response["data"]
        return response

    # --- Wallets ---------------------------------------------------------

    def create_wallet(
        self,
        *,
        name: str,
        wallet_type: str = "standard",
        wallet_purpose: str = "user",
        sweep_task_id: str | None = None,
        gas_sponsorship_enabled: bool = False,
        **audit,
    ) -> dict:
        payload = {
            "name": name[:120],
            "wallet_type": wallet_type,
            "wallet_purpose": wallet_purpose,
            "gas_sponsorship_enabled": gas_sponsorship_enabled,
        }
        if sweep_task_id:
            payload["sweep_task_id"] = str(sweep_task_id)
        return self._unwrap(self.request("POST", "/wallets", payload=payload, **audit))

    def get_wallet_creation_status(self, wallet_id, **audit) -> dict:
        return self._unwrap(self.request("GET", f"/wallets/creation-status/{wallet_id}", **audit))

    def get_deposit_address(self, wallet_id, asset_id, address_type: str, **audit) -> dict:
        query = urlencode({"asset_id": str(asset_id), "address_type": address_type})
        return self._unwrap(self.request("GET", f"/wallets/{wallet_id}/deposit-address?{query}", **audit))

    def get_wallet_balances(self, wallet_id, **audit) -> list:
        response = self._unwrap(self.request("GET", f"/wallets/{wallet_id}/balances", **audit))
        return response if isinstance(response, list) else []

    # --- Transfers -------------------------------------------------------

    def request_withdrawal(
        self,
        *,
        wallet_id,
        asset_id,
        amount: str,
        recipient_address: str,
        idempotency_key: str,
        **audit,
    ) -> dict:
        return self._unwrap(
            self.request(
                "POST",
                f"/wallets/{wallet_id}/request-withdrawal",
                payload={
                    "asset_id": str(asset_id),
                    "amount": amount,
                    "recipient_address": recipient_address,
                },
                idempotency_key=idempotency_key,
                is_signing_call=True,
                **audit,
            )
        )

    def get_withdrawal(self, wallet_id, withdrawal_id, **audit) -> dict:
        return self._unwrap(self.request("GET", f"/wallets/{wallet_id}/withdrawals/{withdrawal_id}", **audit))
