"""Read-only serializers for the public accrual transparency surface.

Customer identity is never exposed on the public epoch/accrual endpoints: the
amounts and the arithmetic are public evidence that rewards track real fleet
output, but who earned what is private. The authenticated earnings endpoint is
scoped to the requesting user by the view, not by a query parameter.
"""

from rest_framework import serializers

from .models import (
    AccrualEpoch,
    EarningsDailySummary,
    EpochRewardPool,
    RewardProjection,
    ShortfallEvent,
    UserAccrual,
)


class AssetRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = __import__("apps.pricing.models", fromlist=["Asset"]).Asset
        fields = ("id", "symbol", "slug", "name", "decimals")


class SkuRefSerializer(serializers.ModelSerializer):
    class Meta:
        from apps.miners.models import MinerSku

        model = MinerSku
        fields = ("id", "name", "slug", "algorithm", "reward_mode")


class EpochRewardPoolSerializer(serializers.ModelSerializer):
    asset = AssetRefSerializer(read_only=True)

    class Meta:
        model = EpochRewardPool
        fields = (
            "id",
            "asset",
            "is_primary",
            "amount_available",
            "amount_reserved",
            "amount_distributed",
            "eur_value",
            "settled_at",
        )


class AccrualEpochSerializer(serializers.ModelSerializer):
    reward_asset = AssetRefSerializer(read_only=True)
    reward_pools = EpochRewardPoolSerializer(many=True, read_only=True)

    class Meta:
        model = AccrualEpoch
        fields = (
            "id",
            "algorithm",
            "reward_asset",
            "period_start",
            "period_end",
            "duration_seconds",
            "status",
            "fleet_hashrate_avg_ths",
            "fleet_hashrate_nominal_ths",
            "fleet_uptime_pct",
            "rigs_online_avg",
            "network_difficulty_avg",
            "energy_consumed_kwh",
            "gross_pool_payout",
            "gross_pool_payout_eur",
            "pool_fee_deducted",
            "payout_tx_count",
            "electricity_cost",
            "electricity_cost_in_asset",
            "eur_rate_used",
            "other_costs_eur",
            "platform_fee_bps",
            "platform_fee_amount",
            "distributable_amount",
            "reserved_amount",
            "sold_hashrate_avg_ths",
            "hashrate_seconds_total",
            "active_miner_count",
            "accrual_count",
            "total_distributed",
            "total_electricity_deducted",
            "total_platform_fee_taken",
            "undistributed_residual",
            "closed_at",
            "settled_at",
            "error_detail",
            "inputs_snapshot",
            "reward_pools",
        )


class UserAccrualSerializer(serializers.ModelSerializer):
    """Public arithmetic for one epoch row. Deliberately excludes `user`."""

    asset = AssetRefSerializer(read_only=True)
    # The stored trace embeds an idempotency key containing the miner UUID
    # ("accrual:<epoch>:<miner>"); publishing it hands out the identifiers
    # that owner-scoped miner endpoints must never leak. Strip it here.
    calculation_trace = serializers.SerializerMethodField()

    def get_calculation_trace(self, obj) -> dict | None:
        trace = obj.calculation_trace
        if isinstance(trace, dict):
            return {key: value for key, value in trace.items() if key != "idempotency_key"}
        return trace

    class Meta:
        model = UserAccrual
        fields = (
            "id",
            "epoch",
            "asset",
            "effective_hashrate_ths",
            "active_seconds",
            "hashrate_seconds",
            "hashrate_share",
            "uptime_pct",
            "gross_amount",
            "electricity_deduction",
            "pool_fee_deduction",
            "platform_fee_deduction",
            "other_deduction",
            "net_amount",
            "eur_value",
            "eur_rate_used",
            "status",
            "posted_at",
            "rounding_residual",
            "calculation_trace",
            "created_at",
        )


class EarningsDailySummarySerializer(serializers.ModelSerializer):
    asset = AssetRefSerializer(read_only=True)

    class Meta:
        model = EarningsDailySummary
        fields = (
            "id",
            "day",
            "asset",
            "gross_amount",
            "electricity_cost_eur",
            "platform_fee",
            "net_amount",
            "net_eur_value",
            "active_miners",
            "total_hashrate_ths",
            "avg_uptime_pct",
            "epochs_settled",
        )


class RewardProjectionSerializer(serializers.ModelSerializer):
    sku = SkuRefSerializer(read_only=True)
    asset = AssetRefSerializer(read_only=True)

    class Meta:
        model = RewardProjection
        fields = (
            "id",
            "sku",
            "asset",
            "hashrate_ths",
            "based_on_epochs",
            "based_on_epoch",
            "window_start",
            "window_end",
            "projected_daily_gross",
            "projected_daily_electricity",
            "projected_daily_platform_fee",
            "projected_daily_net",
            "projected_daily_net_eur",
            "min_daily_net",
            "max_daily_net",
            "stddev_daily_net",
            "confidence",
            "computed_at",
            "is_stale",
            "assumptions",
        )


class ShortfallEventSerializer(serializers.ModelSerializer):
    asset = AssetRefSerializer(read_only=True)

    class Meta:
        model = ShortfallEvent
        fields = (
            "id",
            "epoch",
            "asset",
            "expected_distributable",
            "actual_distributable",
            "shortfall_amount",
            "shortfall_eur",
            "shortfall_pct",
            "reason",
            "detail",
            "affected_user_count",
            "affected_miner_count",
            "resolution",
            "covered_amount",
            "customer_disclosure_published",
            "detected_at",
        )
