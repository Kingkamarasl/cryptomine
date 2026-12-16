"""Public asset catalogue endpoints.

Read-only. The list is deliberately public: a visitor deciding whether to
register needs to know which coins and chains are supported.

``/pricing/feed/`` is the platform's own normalised feed: it adapts the public
CoinGecko markets list to the row shape ``refresh_price_quotes`` accepts, so
the generic scheduled task never needs provider-specific logic.
"""
import logging
from decimal import Decimal, InvalidOperation

import httpx
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Asset, AssetStatus
from .serializers import AssetSerializer

logger = logging.getLogger("apps.pricing.views")

COINGECKO_MARKETS_URL = "https://api.coingecko.com/api/v3/coins/markets"
FEED_CACHE_KEY = "pricing:feed:v1"
FEED_CACHE_SECONDS = 60


@extend_schema(tags=["pricing"])
class AssetListView(generics.ListAPIView):
    """GET /api/v1/pricing/assets/

    Enabled assets only. Delisted and maintenance assets are excluded so the
    client never offers a deposit address that cannot be credited.
    """

    serializer_class = AssetSerializer
    permission_classes = (AllowAny,)
    authentication_classes = ()
    pagination_class = None

    @extend_schema(
        summary="Supported assets",
        description="Every enabled asset, ordered for display. Public.",
        responses={200: AssetSerializer(many=True)},
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return Asset.objects.filter(status=AssetStatus.ENABLED).order_by("sort_order", "symbol")


@extend_schema(tags=["pricing"])
class PriceFeedView(APIView):
    """GET /api/v1/pricing/feed/

    Live EUR rates for every asset whose CoinGecko ticker matches the asset
    symbol. Chain-wrapped duplicates (USDT on EVM and on Tron) share one market
    price, so the response expands them to one row per slug - the refresh
    task's resolver skips ambiguous tickers on purpose and would otherwise
    never price them. Public read-only market data, cached for a minute.
    """

    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        summary="Normalised price feed",
        description=(
            "EUR rates for the supported assets, shaped for the scheduled "
            "refresh task: one row per asset slug with source and capture time. "
            "Upstream failures return 502 so stale rates are never republished. "
            "Public."
        ),
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        cached = cache.get(FEED_CACHE_KEY)
        if cached is not None:
            return Response(cached)

        try:
            upstream = httpx.get(
                COINGECKO_MARKETS_URL,
                params={
                    "vs_currency": "eur",
                    "order": "market_cap_desc",
                    "per_page": 250,
                    "page": 1,
                },
                timeout=settings.PRICE_FEED_TIMEOUT_SECONDS,
            )
            upstream.raise_for_status()
            payload = upstream.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("price_feed_upstream_unavailable error=%s", exc)
            return Response({"detail": "Price feed upstream unavailable."}, status=status.HTTP_502_BAD_GATEWAY)

        # {SYMBOL: [slug, ...]} for every asset we hold; CoinGecko tickers are
        # matched case-insensitively against the asset symbol.
        slugs_by_symbol: dict[str, list[str]] = {}
        for symbol, slug in Asset.objects.values_list("symbol", "slug"):
            slugs_by_symbol.setdefault(symbol.upper(), []).append(slug)

        captured_at = timezone.now().isoformat()
        rows = []
        for coin in payload if isinstance(payload, list) else []:
            if not isinstance(coin, dict):
                continue
            try:
                rate = Decimal(str(coin.get("current_price")))
            except (InvalidOperation, TypeError, ValueError):
                continue
            if rate <= 0:
                continue
            for slug in slugs_by_symbol.get(str(coin.get("symbol") or "").upper(), []):
                rows.append(
                    {
                        "asset_slug": slug,
                        "currency": "EUR",
                        "rate": str(rate),
                        "source": "coingecko",
                        "captured_at": captured_at,
                    }
                )

        if payload and not rows:
            logger.warning("price_feed_no_matching_assets upstream_rows=%s", len(payload))

        body = {"source": "coingecko", "currency": "EUR", "prices": rows}
        cache.set(FEED_CACHE_KEY, body, FEED_CACHE_SECONDS)
        return Response(body)
