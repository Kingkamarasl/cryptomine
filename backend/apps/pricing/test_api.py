"""API tests for the public asset catalogue and the normalised price feed."""
from decimal import Decimal
from unittest.mock import patch

import httpx
from django.core.cache import cache
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.test import APITestCase

from apps.pricing.models import Asset, AssetStatus
from apps.pricing.tasks import refresh_price_quotes


class AssetCatalogueTests(APITestCase):
    url = "/api/v1/pricing/assets/"

    def test_public_no_authentication_required(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

    def test_returns_seeded_assets(self):
        response = self.client.get(self.url)
        slugs = {row["slug"] for row in response.data}
        self.assertIn("bitcoin-btc", slugs)
        self.assertIn("usdt-tron", slugs)

    def test_excludes_non_enabled_assets(self):
        Asset.objects.create(
            symbol="XYZ",
            chain="evm",
            name="Delisted Coin",
            slug="xyz-evm",
            decimals=18,
            status=AssetStatus.DELISTED,
        )
        response = self.client.get(self.url)
        slugs = {row["slug"] for row in response.data}
        self.assertNotIn("xyz-evm", slugs)
        for row in response.data:
            self.assertEqual(row["status"], AssetStatus.ENABLED)

    def test_asset_shape_supports_deposit_ui(self):
        response = self.client.get(self.url)
        row = next(item for item in response.data if item["slug"] == "bitcoin-btc")
        for field in (
            "id",
            "symbol",
            "chain",
            "name",
            "slug",
            "decimals",
            "deposit_enabled",
            "withdraw_enabled",
            "confirmations_required",
            "min_withdrawal",
            "withdrawal_fee_flat",
            "last_known_rate",
        ):
            self.assertIn(field, row)
        self.assertEqual(row["symbol"], "BTC")
        self.assertEqual(row["chain"], "btc")


class PriceFeedEndpointTests(APITestCase):
    url = "/api/v1/pricing/feed/"

    class FakeUpstream:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    MARKETS = [
        {"id": "bitcoin", "symbol": "btc", "current_price": 42000.5},
        {"id": "tether", "symbol": "usdt", "current_price": 0.9999},
        {"id": "dogecoin", "symbol": "doge", "current_price": 0.1},
        {"id": "broken", "symbol": "zzz", "current_price": None},
    ]

    def setUp(self):
        cache.clear()

    @patch("apps.pricing.views.httpx.get")
    def test_normalises_market_prices_to_per_slug_rows(self, get):
        get.return_value = self.FakeUpstream(self.MARKETS)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.data["currency"], "EUR")
        rows = {row["asset_slug"]: row for row in response.data["prices"]}
        # One market price for USDT expands to every chain-wrapped row; coins
        # we do not list and unusable prices are dropped before the task sees
        # them, so the resolver never logs them as unknown.
        self.assertEqual(set(rows), {"bitcoin-btc", "usdt-evm", "usdt-tron"})
        self.assertEqual(rows["bitcoin-btc"]["rate"], "42000.5")
        self.assertEqual(rows["usdt-evm"]["rate"], "0.9999")
        for row in rows.values():
            self.assertEqual(row["currency"], "EUR")
            self.assertEqual(row["source"], "coingecko")
            self.assertIsNotNone(parse_datetime(row["captured_at"]))

    @patch("apps.pricing.views.httpx.get")
    def test_is_public_and_cached(self, get):
        get.return_value = self.FakeUpstream(self.MARKETS)

        first = self.client.get(self.url)
        second = self.client.get(self.url)

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(second.data, first.data)
        self.assertEqual(get.call_count, 1)

    @patch("apps.pricing.views.httpx.get", side_effect=httpx.ConnectError("offline"))
    def test_upstream_failure_returns_502_without_caching(self, get):
        response = self.client.get(self.url)
        retry = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(retry.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(get.call_count, 2)

    @patch("apps.pricing.views.httpx.get")
    def test_payload_is_accepted_by_the_refresh_task(self, get):
        get.return_value = self.FakeUpstream(self.MARKETS)
        feed = self.client.get(self.url).data
        # The scheduled task fetches PRICE_FEED_URL with plain httpx.get, so the
        # same mock serves both calls: first the view's upstream fetch, then the
        # task's fetch of the view's own payload.
        get.side_effect = [self.FakeUpstream(feed)]

        with self.settings(PRICE_FEED_URL=self.url):
            result = refresh_price_quotes(captured_at="2026-01-01T12:00:00+00:00")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["quotes_created"], 3)
        btc = Asset.objects.get(slug="bitcoin-btc")
        self.assertEqual(btc.last_known_rate, Decimal("42000.5"))
        self.assertEqual(btc.last_rate_at.isoformat(), "2026-01-01T12:00:00+00:00")
        self.assertEqual(Asset.objects.get(slug="usdt-tron").last_known_rate, Decimal("0.9999"))
