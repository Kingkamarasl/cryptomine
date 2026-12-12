"""Serializers for the public asset catalogue.

Assets are public data: a visitor must be able to see which coins the platform
supports and their deposit/withdraw constraints before creating an account.
"""
from rest_framework import serializers

from .models import Asset, PriceQuote


class AssetSerializer(serializers.ModelSerializer):
    class Meta:
        model = Asset
        fields = (
            "id",
            "symbol",
            "chain",
            "name",
            "slug",
            "decimals",
            "is_native",
            "contract_address",
            "status",
            "deposit_enabled",
            "withdraw_enabled",
            "rent_payment_enabled",
            "reward_asset",
            "confirmations_required",
            "min_deposit_credit",
            "dust_threshold",
            "min_withdrawal",
            "max_withdrawal_per_day",
            "withdrawal_fee_flat",
            "withdrawal_fee_bps",
            "reference_currency",
            "last_known_rate",
            "last_rate_at",
            "sort_order",
            "explorer_tx_url_template",
        )


class PriceQuoteSerializer(serializers.ModelSerializer):
    class Meta:
        model = PriceQuote
        fields = ("asset", "currency", "rate", "source", "captured_at", "is_stale_override")
