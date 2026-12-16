"""Real-world ingestion for pool payouts and rig telemetry.

Two kinds of real data flow in here, deliberately kept separate from the
simulator:

* **Pool payouts** (`record_pool_payout`, `ingest_pool`) — the only thing that
  creates distributable rewards. Three pull/push providers are supported:
  `generic_api` (poll a pool statistics endpoint returning a JSON list),
  `mempool_btc` (watch the payout address on-chain via mempool.space), and
  signed webhook push. Recording is idempotent on (pool, tx_hash), so a
  redelivered poll or webhook can never double-count a payout.

* **Rig telemetry** (`record_telemetry`, `poll_rig_collector`) — evidence of
  what rigs actually did. Sources, in precedence order: `rig_agent` (signed
  push from an on-rig agent), `rig_http` (server polls `collector_url`), and
  finally `simulator` (physics model, only when no real sample is recent).
  Payload keys are parsed flexibly because miner firmware/agent JSON dialects
  vary; the canonical names are documented in docs/ingestion.md.

HTTP access goes through module-level `httpx.get` so tests can patch it, the
same pattern as apps.pricing.tasks.
"""
import hashlib
import hmac
import logging
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import httpx
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import MiningPool, MiningRig, PoolPayout, RigTelemetry

logger = logging.getLogger("apps.fleet.ingest")

ZERO = Decimal("0")
SIGNATURE_HEADER = "X-Signature"
HTTP_TIMEOUT_SECONDS = 10
COLLECTOR_TIMEOUT_SECONDS = 5


class IngestError(ValueError):
    """A payload or upstream response could not be ingested."""


# ---------------------------------------------------------------------------
# Signing
# ---------------------------------------------------------------------------

def sign_payload(secret: str, raw_body: bytes) -> str:
    """HMAC-SHA256 hex signature of a raw webhook/ingest body."""
    return hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, raw_body: bytes, signature: str) -> bool:
    """Constant-time check of an X-Signature header value."""
    if not secret or not signature:
        return False
    expected = sign_payload(secret, raw_body)
    return hmac.compare_digest(expected, signature.strip().lower().removeprefix("sha256="))


# ---------------------------------------------------------------------------
# Flexible parsing helpers
# ---------------------------------------------------------------------------

def _to_decimal(value) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _get(item: dict, *keys, default=None):
    for key in keys:
        if isinstance(item, dict) and item.get(key) is not None:
            return item[key]
    return default


def parse_flexible_datetime(value) -> datetime | None:
    """Accept ISO strings and epoch seconds/milliseconds."""
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        ts = float(value)
        if ts > 10_000_000_000:  # milliseconds
            ts /= 1000.0
        try:
            parsed = datetime.fromtimestamp(ts, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, str):
        parsed = parse_datetime(value)
        if parsed is None:
            return None
    else:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def extract_items(payload) -> list[dict]:
    """Pull the payout/sample list out of common envelope shapes."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("payouts", "data", "results", "transactions", "items", "history"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
            if isinstance(value, dict):
                nested = extract_items(value)
                if nested:
                    return nested
        return [payload]
    raise IngestError("Payload must be a JSON object or list.")


# ---------------------------------------------------------------------------
# Pool payouts
# ---------------------------------------------------------------------------

def normalize_payout_item(item: dict, pool: MiningPool) -> dict:
    """Map one upstream payout record onto PoolPayout creation kwargs."""
    asset = pool.payout_asset
    amount = _to_decimal(_get(item, "amount", "value", "payout_amount", "quantity", "btc"))
    if amount is None and _get(item, "amount_sat", "amount_sats", "satoshis") is not None:
        sats = _to_decimal(_get(item, "amount_sat", "amount_sats", "satoshis")) or ZERO
        amount = sats / (Decimal(10) ** asset.decimals)
    if amount is None or amount <= 0:
        raise IngestError(f"Payout item has no positive amount: {str(item)[:200]!r}")

    tx_hash = str(_get(item, "tx_hash", "txid", "hash", "transaction_id", default="") or "")
    received_at = parse_flexible_datetime(
        _get(item, "received_at", "timestamp", "time", "date", "created_at", "paid_at", "block_time")
    )
    return {
        "amount": amount,
        "tx_hash": tx_hash[:190],
        "received_at": received_at,
        "eur_value": _to_decimal(_get(item, "eur_value", "eur", "fiat_value")) or ZERO,
        "eur_rate_used": _to_decimal(_get(item, "eur_rate_used", "rate")) or ZERO,
        "hashrate_contributed_ths": _to_decimal(
            _get(item, "hashrate_contributed_ths", "hashrate_ths")
        ) or ZERO,
        "shares_accepted": int(_to_decimal(_get(item, "shares_accepted")) or 0),
        "raw_payload": item,
    }


def record_pool_payout(pool: MiningPool, *, source: str, **kwargs) -> tuple[PoolPayout, bool]:
    """Create a PoolPayout exactly once per (pool, tx_hash).

    Returns ``(row, created)``. A replayed tx_hash returns the existing row
    with ``created=False`` so polls/webhooks can be safely redelivered.
    Payouts without a tx_hash are always recorded as new — callers with
    tx-less sources must dedupe upstream (the generic API contract asks
    pools to include one).
    """
    tx_hash = kwargs.get("tx_hash") or ""
    if tx_hash:
        existing = PoolPayout.objects.filter(pool=pool, tx_hash=tx_hash).first()
        if existing is not None:
            return existing, False
    raw_payload = dict(kwargs.get("raw_payload") or {})
    raw_payload.setdefault("ingest_source", source)
    payout = PoolPayout.objects.create(
        pool=pool,
        asset=pool.payout_asset,
        amount=kwargs["amount"],
        tx_hash=tx_hash,
        received_at=kwargs.get("received_at") or timezone.now(),
        eur_value=kwargs.get("eur_value") or ZERO,
        eur_rate_used=kwargs.get("eur_rate_used") or ZERO,
        hashrate_contributed_ths=kwargs.get("hashrate_contributed_ths") or ZERO,
        shares_accepted=kwargs.get("shares_accepted") or 0,
        facility_id=kwargs.get("facility_id"),
        raw_payload=raw_payload,
    )
    return payout, True


def _fetch_mempool_payouts(pool: MiningPool) -> tuple[int, int]:
    """Watch payout_address on-chain. Returns (created, duplicates)."""
    address = (pool.payout_address or "").strip()
    if not address:
        raise IngestError("mempool_btc provider requires payout_address.")
    base = (pool.api_base_url or "https://mempool.space").rstrip("/")
    response = httpx.get(f"{base}/api/address/{address}/txs", timeout=HTTP_TIMEOUT_SECONDS)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise IngestError("mempool.space returned a non-list response.")

    created = duplicates = 0
    for tx in payload:
        if not isinstance(tx, dict):
            continue
        status = tx.get("status") or {}
        if not status.get("confirmed"):
            continue  # unconfirmed payouts can still revert; ingest once confirmed
        sats = sum(
            int(vout.get("value") or 0)
            for vout in (tx.get("vout") or [])
            if isinstance(vout, dict) and vout.get("scriptpubkey_address") == address
        )
        if sats <= 0:
            continue
        amount = Decimal(sats) / (Decimal(10) ** pool.payout_asset.decimals)
        _row, was_created = record_pool_payout(
            pool,
            source="mempool_btc",
            amount=amount,
            tx_hash=str(tx.get("txid") or ""),
            received_at=parse_flexible_datetime(status.get("block_time")),
            raw_payload={"txid": tx.get("txid"), "confirmed": True, "satoshis": sats},
        )
        created += int(was_created)
        duplicates += int(not was_created)
    return created, duplicates


def _fetch_generic_api_payouts(pool: MiningPool) -> tuple[int, int]:
    url = (pool.api_base_url or "").strip()
    if not url:
        raise IngestError("generic_api provider requires api_base_url.")
    headers = {"Accept": "application/json"}
    if pool.api_key_encrypted:
        headers["Authorization"] = f"Bearer {pool.api_key_encrypted}"
    response = httpx.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
    response.raise_for_status()
    items = extract_items(response.json())
    created = duplicates = errors = 0
    for item in items:
        try:
            kwargs = normalize_payout_item(item, pool)
        except IngestError as exc:
            errors += 1
            logger.warning("pool_ingest_item_skipped pool=%s error=%s", pool.pk, exc)
            continue
        _row, was_created = record_pool_payout(pool, source="generic_api", **kwargs)
        created += int(was_created)
        duplicates += int(not was_created)
    if errors and not items:
        raise IngestError(f"All {errors} payout item(s) failed to parse.")
    return created, duplicates


def ingest_pool(pool: MiningPool) -> dict:
    """Run one pull-ingestion pass for a pool and stamp its ingest status.

    Manual/webhook pools are push-only and report ``skipped``.
    """
    result = {"pool_id": str(pool.pk), "provider": pool.ingest_provider, "created": 0, "duplicates": 0, "skipped": False}
    try:
        if pool.ingest_provider == "mempool_btc":
            result["created"], result["duplicates"] = _fetch_mempool_payouts(pool)
        elif pool.ingest_provider == "generic_api":
            result["created"], result["duplicates"] = _fetch_generic_api_payouts(pool)
        else:
            result["skipped"] = True
        pool.last_ingest_status = "ok"
        pool.last_ingest_error = ""
    except Exception as exc:  # noqa: BLE001 - one bad pool must not stop the others
        logger.exception("pool_ingest_failed pool=%s provider=%s", pool.pk, pool.ingest_provider)
        pool.last_ingest_status = "error"
        pool.last_ingest_error = f"{type(exc).__name__}: {exc}"[:1000]
        result["error"] = pool.last_ingest_error
    pool.last_ingest_at = timezone.now()
    pool.save(update_fields=["last_ingest_at", "last_ingest_status", "last_ingest_error", "updated_at"])
    return result


# ---------------------------------------------------------------------------
# Rig telemetry
# ---------------------------------------------------------------------------

def _average_numbers(value) -> float | None:
    if isinstance(value, list):
        nums = [float(v) for v in value if isinstance(v, (int, float))]
        return sum(nums) / len(nums) if nums else None
    return float(value) if isinstance(value, (int, float)) else None


def normalize_telemetry_sample(payload: dict) -> dict:
    """Map a flexible rig/agent JSON sample onto RigTelemetry kwargs."""
    if not isinstance(payload, dict):
        raise IngestError("Telemetry payload must be a JSON object.")

    hashrate = _to_decimal(_get(payload, "hashrate_ths", "hashrate", "hash_rate_ths", "ths", "MH_s"))
    power = _to_decimal(_get(payload, "power_actual_w", "power_w", "power", "watts"))
    if hashrate is None and power is None:
        raise IngestError("Telemetry sample carries neither hashrate nor power.")
    if hashrate is not None and hashrate < 0:
        raise IngestError("Hashrate cannot be negative.")

    temp_board = _to_decimal(_get(payload, "temp_board_c", "board_temp_c", "temp_board", "avg_board_temp"))
    if temp_board is None:
        avg = _average_numbers(_get(payload, "board_temps", "temps", "boards"))
        temp_board = Decimal(str(avg)) if avg is not None else None
    temp_chip = _to_decimal(_get(payload, "temp_chip_c", "chip_temp_c", "temp_chip"))
    for label, temp in (("board", temp_board), ("chip", temp_chip)):
        if temp is not None and not (Decimal("-50") <= temp <= Decimal("200")):
            raise IngestError(f"{label} temperature out of plausible range: {temp}")

    fan_rpm_raw = _get(payload, "fan_rpm", "fan_speed_rpm")
    if fan_rpm_raw is None and isinstance(_get(payload, "fans"), list):
        fan_rpm_raw = max((float(v) for v in payload["fans"] if isinstance(v, (int, float))), default=None)
    fan_fraction = _get(payload, "fan", "fan_fraction")
    if fan_rpm_raw is None and isinstance(fan_fraction, (int, float)):
        fan_rpm_raw = float(fan_fraction) * 6500 if float(fan_fraction) <= 1 else float(fan_fraction)

    return {
        "hashrate_ths": hashrate or ZERO,
        "accepted_shares": max(0, int(_to_decimal(_get(payload, "accepted_shares")) or 0)),
        "rejected_shares": max(0, int(_to_decimal(_get(payload, "rejected_shares")) or 0)),
        "stale_shares": max(0, int(_to_decimal(_get(payload, "stale_shares")) or 0)),
        "temp_board_c": float(temp_board) if temp_board is not None else None,
        "temp_chip_c": float(temp_chip) if temp_chip is not None else None,
        "power_actual_w": power or ZERO,
        "fan_rpm": int(fan_rpm_raw) if fan_rpm_raw is not None else None,
        "uptime_seconds": max(0, int(_to_decimal(_get(payload, "uptime_seconds", "uptime")) or 0)),
        "is_mining": bool(_get(payload, "is_mining", default=(hashrate or ZERO) > 0)),
        "recorded_at": parse_flexible_datetime(_get(payload, "recorded_at", "timestamp", "time")),
        "raw_payload": payload,
    }


def record_telemetry(rig: MiningRig, sample: dict, *, source: str) -> RigTelemetry:
    """Persist one normalized sample from a real collector (append-only)."""
    return RigTelemetry.objects.create(
        rig=rig,
        recorded_at=sample.get("recorded_at") or timezone.now(),
        hashrate_ths=sample["hashrate_ths"],
        accepted_shares=sample["accepted_shares"],
        rejected_shares=sample["rejected_shares"],
        stale_shares=sample["stale_shares"],
        temp_board_c=sample["temp_board_c"],
        temp_chip_c=sample["temp_chip_c"],
        power_actual_w=sample["power_actual_w"],
        fan_rpm=sample["fan_rpm"],
        uptime_seconds=sample["uptime_seconds"],
        is_mining=sample["is_mining"],
        source=source,
        raw_payload=sample.get("raw_payload") or {},
    )


def poll_rig_collector(rig: MiningRig) -> RigTelemetry:
    """Poll one rig's collector_url and record the sample.

    Raises on failure after stamping last_collector_* so the dead feed is
    visible in the admin/API instead of failing silently.
    """
    url = (rig.collector_url or "").strip()
    if not url:
        raise IngestError("collector_url is blank.")
    try:
        response = httpx.get(url, headers={"Accept": "application/json"}, timeout=COLLECTOR_TIMEOUT_SECONDS)
        response.raise_for_status()
        sample = normalize_telemetry_sample(response.json())
        telemetry = record_telemetry(rig, sample, source="rig_http")
    except Exception as exc:  # noqa: BLE001 - stamp, then let the task log and continue
        rig.last_collector_at = timezone.now()
        rig.last_collector_status = "error"
        rig.last_collector_error = f"{type(exc).__name__}: {exc}"[:1000]
        rig.save(update_fields=["last_collector_at", "last_collector_status", "last_collector_error", "updated_at"])
        raise
    rig.last_collector_at = timezone.now()
    rig.last_collector_status = "ok"
    rig.last_collector_error = ""
    rig.save(update_fields=["last_collector_at", "last_collector_status", "last_collector_error", "updated_at"])
    return telemetry
