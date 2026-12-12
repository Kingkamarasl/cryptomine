"""Scheduled price-feed task.

Prices are for valuation and compliance thresholds only, never for settlement.
The feed is optional: with no ``PRICE_FEED_URL`` configured the task returns a
clear skipped result and makes no network call. ``PriceQuote`` is append-only -
a repeated capture never rewrites a historical rate.
"""
import logging
from datetime import datetime
from decimal import Decimal, InvalidOperation

import httpx
from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import Asset, FiatCurrency, PriceQuote

logger = logging.getLogger("apps.pricing.tasks")

SOURCE = "price_feed"
RATE_KEYS = ("rate", "price", "last", "value")


def _as_datetime(value: str | datetime | None) -> str | None:
    """Validate an optional timestamp supplied by the feed/task caller."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if parse_datetime(value) is None:
        raise ValueError(f"Invalid ISO datetime: {value!r}")
    return value


def _mapping_to_rows(mapping: dict) -> list[dict]:
    """Normalise ``{SYMBOL: rate}`` and ``{SYMBOL: {EUR: rate}}`` payloads."""
    rows: list[dict] = []
    for symbol, info in mapping.items():
        if not isinstance(info, dict):
            rows.append({"symbol": symbol, "rate": info})
        elif any(key in info for key in RATE_KEYS):
            rows.append({"symbol": symbol, **info})
        else:
            for currency, rate in info.items():
                rows.append({"symbol": symbol, "currency": currency, "rate": rate})
    return rows


def _feed_rows(payload: object) -> list[dict]:
    """Accept the common feed shapes without trusting their contents."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("prices", "data", "quotes", "rates"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
            if isinstance(value, dict):
                return _mapping_to_rows(value)
        return _mapping_to_rows(payload)
    return []


def _resolve_asset(row: dict) -> Asset | None:
    """Resolve a feed row to exactly one asset; ambiguity is skipped, not guessed."""
    slug = str(row.get("asset_slug") or row.get("slug") or "")
    if slug:
        asset = Asset.objects.filter(slug=slug).first()
        if asset is None:
            logger.warning("price_feed_unknown_asset slug=%s", slug)
        return asset

    symbol = str(row.get("symbol") or row.get("asset") or "").upper()
    if not symbol:
        return None
    candidates = Asset.objects.filter(symbol=symbol)
    chain = str(row.get("chain") or "")
    if chain:
        candidates = candidates.filter(chain=chain.lower())
    matches = list(candidates[:2])
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        logger.warning("price_feed_ambiguous_asset symbol=%s - specify slug or chain", symbol)
    else:
        logger.warning("price_feed_unknown_asset symbol=%s chain=%s", symbol, chain)
    return None


@shared_task(name="apps.pricing.tasks.refresh_price_quotes")
def refresh_price_quotes(captured_at: str | None = None) -> dict:
    """Fetch the configured feed, append new quotes and refresh asset denormalisation."""
    url = str(getattr(settings, "PRICE_FEED_URL", "") or "")
    if not url:
        logger.warning("price_feed_skipped reason=pricing_not_configured")
        return {
            "status": "skipped",
            "skipped": True,
            "reason": "price_feed_not_configured",
            "message": "PRICE_FEED_URL is not configured; no quotes were fetched.",
            "quotes_created": 0,
        }

    timestamp = _as_datetime(captured_at) or timezone.now().isoformat()
    captured = parse_datetime(timestamp)
    default_currency = str(getattr(settings, "PRICE_FEED_CURRENCY", "EUR") or "EUR").upper()
    source = str(getattr(settings, "PRICE_FEED_SOURCE", SOURCE) or SOURCE)[:64]
    timeout = getattr(settings, "PRICE_FEED_TIMEOUT_SECONDS", 10)

    try:
        response = httpx.get(url, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("price_feed_unavailable url=%s error=%s", url, exc)
        return {
            "status": "error",
            "skipped": False,
            "reason": "price_feed_unavailable",
            "error": str(exc),
            "quotes_created": 0,
        }

    created = 0
    duplicates = 0
    rejected = 0
    assets_updated = 0
    with transaction.atomic():
        for row in _feed_rows(payload):
            asset = _resolve_asset(row)
            if asset is None:
                rejected += 1
                continue
            currency = str(row.get("currency") or default_currency).upper()
            if currency not in FiatCurrency.values:
                logger.warning("price_feed_unsupported_currency currency=%s", currency)
                rejected += 1
                continue
            raw_rate = next((row[key] for key in RATE_KEYS if row.get(key) is not None), None)
            try:
                rate = Decimal(str(raw_rate))
            except (InvalidOperation, TypeError):
                logger.warning("price_feed_invalid_rate asset=%s rate=%r", asset.slug, raw_rate)
                rejected += 1
                continue
            if rate < 0:
                rejected += 1
                continue
            row_source = str(row.get("source") or source)[:64]
            row_time = _as_datetime(row.get("captured_at")) or timestamp

            quote, was_created = PriceQuote.objects.get_or_create(
                asset=asset,
                currency=currency,
                source=row_source,
                captured_at=row_time,
                defaults={"rate": rate, "is_stale_override": False},
            )
            if not was_created:
                duplicates += 1
                continue
            created += 1
            # Historical quotes stay immutable; only advance the denormalisation
            # when this observation is newer than the one currently displayed.
            advanced = Asset.objects.filter(pk=asset.pk).filter(
                Q(last_rate_at__isnull=True) | Q(last_rate_at__lt=captured)
            ).update(last_known_rate=rate, last_rate_at=captured)
            assets_updated += advanced

    if rejected:
        logger.warning("price_feed_rows_rejected count=%s", rejected)
    logger.info("price_feed_refreshed created=%s duplicates=%s assets=%s", created, duplicates, assets_updated)
    return {
        "status": "ok",
        "skipped": False,
        "quotes_created": created,
        "duplicates": duplicates,
        "rows_rejected": rejected,
        "assets_updated": assets_updated,
        "captured_at": timestamp,
    }


__all__ = ["refresh_price_quotes"]
