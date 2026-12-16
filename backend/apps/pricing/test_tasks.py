"""Price feed task tests: skipped by default, append-only when configured."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import httpx
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Asset, PriceQuote
from .tasks import refresh_price_quotes

CAPTURED = "2026-01-01T12:00:00+00:00"


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class RefreshPriceQuotesTests(TestCase):
    @override_settings(PRICE_FEED_URL="")
    def test_skipped_without_a_configured_feed_and_no_network_call(self):
        with patch("httpx.get") as get:
            result = refresh_price_quotes()

        self.assertEqual(result["status"], "skipped")
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "price_feed_not_configured")
        self.assertEqual(result["quotes_created"], 0)
        get.assert_not_called()
        self.assertEqual(PriceQuote.objects.count(), 0)

    @override_settings(PRICE_FEED_URL="https://feed.test/prices")
    def test_appends_quote_updates_asset_and_is_idempotent(self):
        payload = {
            "prices": [
                {"symbol": "BTC", "currency": "EUR", "rate": "61000", "source": "testfeed"},
            ]
        }
        with patch("httpx.get", return_value=FakeResponse(payload)) as get:
            first = refresh_price_quotes(captured_at=CAPTURED)
            second = refresh_price_quotes(captured_at=CAPTURED)

        self.assertEqual(first["quotes_created"], 1)
        self.assertEqual(second["duplicates"], 1)
        self.assertEqual(second["quotes_created"], 0)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args.kwargs["timeout"], 10)
        quote = PriceQuote.objects.get()
        self.assertEqual(quote.rate, Decimal("61000"))
        self.assertEqual(quote.source, "testfeed")
        asset = Asset.objects.get(slug="bitcoin-btc")
        self.assertEqual(asset.last_known_rate, Decimal("61000"))
        self.assertEqual(asset.last_rate_at.isoformat(), CAPTURED)

    @override_settings(PRICE_FEED_URL="https://feed.test/prices")
    def test_historical_quotes_are_never_overwritten(self):
        asset = Asset.objects.get(slug="bitcoin-btc")
        old_time = timezone.now() - timedelta(days=30)
        old = PriceQuote.objects.create(
            asset=asset, currency="EUR", rate=Decimal("50000"), source="testfeed", captured_at=old_time
        )
        payload = {"prices": [{"asset_slug": "bitcoin-btc", "rate": "62000", "source": "testfeed"}]}

        with patch("httpx.get", return_value=FakeResponse(payload)):
            result = refresh_price_quotes(captured_at=CAPTURED)

        self.assertEqual(result["quotes_created"], 1)
        old.refresh_from_db()
        self.assertEqual(old.rate, Decimal("50000"))
        self.assertEqual(PriceQuote.objects.count(), 2)
        asset.refresh_from_db()
        self.assertEqual(asset.last_known_rate, Decimal("62000"))

    @override_settings(PRICE_FEED_URL="https://feed.test/prices")
    def test_ambiguous_or_unknown_symbols_are_skipped(self):
        payload = {
            "prices": [
                {"symbol": "USDT", "rate": "1"},  # several chains: ambiguous
                {"symbol": "NOTACOIN", "rate": "2"},
                {"symbol": "ETH", "currency": "EUR", "rate": "3000", "source": "testfeed"},
            ]
        }
        with patch("httpx.get", return_value=FakeResponse(payload)):
            result = refresh_price_quotes(captured_at=CAPTURED)

        self.assertEqual(result["quotes_created"], 1)
        self.assertEqual(result["rows_rejected"], 2)
        self.assertEqual(PriceQuote.objects.get().asset.slug, "ether-evm")

    @override_settings(PRICE_FEED_URL="https://feed.test/prices")
    def test_feed_error_returns_error_result_without_writing(self):

        with patch("httpx.get", side_effect=httpx.ConnectError("offline")):
            result = refresh_price_quotes()

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["quotes_created"], 0)
        self.assertEqual(PriceQuote.objects.count(), 0)
