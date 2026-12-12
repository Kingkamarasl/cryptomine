"""Read-only serializers for the public miner catalogue.

Nothing here advertises a guaranteed return: only contracted hashrate, real
costs and realised lifetime figures are exposed.
"""
from rest_framework import serializers

from apps.fleet.models import RigTelemetry
from apps.miners.allocations import available_hashrate_for_sku
from apps.fleet.serializers import RigTelemetrySampleSerializer

from .models import HardwareModule, MinerSku, VirtualMiner


class MinerSkuSerializer(serializers.ModelSerializer):
    reward_asset = serializers.SlugRelatedField(slug_field="symbol", read_only=True)
    rental_asset = serializers.SlugRelatedField(slug_field="symbol", read_only=True)
    capacity_remaining = serializers.IntegerField(read_only=True)
    fleet_available_hashrate_ths = serializers.SerializerMethodField()
    fleet_available_units = serializers.SerializerMethodField()

    def _fleet_available(self, obj):
        if not hasattr(obj, "_fleet_available_hashrate_cache"):
            obj._fleet_available_hashrate_cache = available_hashrate_for_sku(obj)
        return obj._fleet_available_hashrate_cache

    def get_fleet_available_hashrate_ths(self, obj):
        return str(self._fleet_available(obj))

    def get_fleet_available_units(self, obj):
        if obj.base_hashrate_ths <= 0:
            return 0
        return int(self._fleet_available(obj) // obj.base_hashrate_ths)

    class Meta:
        model = MinerSku
        fields = (
            "id",
            "name",
            "slug",
            "tier_name",
            "description",
            "marketing_summary",
            "image_url",
            "hardware_class",
            "reference_hardware",
            "algorithm",
            "reward_asset",
            "rental_asset",
            "base_hashrate_ths",
            "base_power_w",
            "base_efficiency_jth",
            "rental_price",
            "billing_period",
            "min_term_periods",
            "max_term_periods",
            "auto_renew_default",
            "reward_mode",
            "platform_fee_bps",
            "electricity_fee_bps",
            "meter_electricity",
            "pool_fee_passthrough",
            "total_supply",
            "sold_count",
            "capacity_remaining",
            "fleet_available_hashrate_ths",
            "fleet_available_units",
            "requires_kyc_tier",
            "is_featured",
            "is_active",
            "specs",
            "sort_order",
        )


class HardwareModuleSerializer(serializers.ModelSerializer):
    price_asset = serializers.SlugRelatedField(slug_field="symbol", read_only=True)

    class Meta:
        model = HardwareModule
        fields = (
            "id",
            "name",
            "slug",
            "module_type",
            "tier_label",
            "description",
            "image_url",
            "hashrate_bonus_ths",
            "efficiency_multiplier",
            "power_draw_w_delta",
            "stability_bonus_pct",
            "price",
            "price_asset",
            "is_one_time_purchase",
            "lifetime_of_parent",
            "max_per_miner",
            "max_total_platform",
            "requires_kyc_tier",
            "status",
            "specs",
            "sort_order",
        )


class VirtualMinerDetailSerializer(serializers.ModelSerializer):
    """Public detail view of a miner. Owner identity is deliberately excluded."""

    sku = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    sku_name = serializers.CharField(source="sku.name", read_only=True)
    sku_hardware_class = serializers.CharField(source="sku.hardware_class", read_only=True)
    sku_reference_hardware = serializers.CharField(source="sku.reference_hardware", read_only=True)
    sku_image_url = serializers.CharField(source="sku.image_url", read_only=True)
    sku_specs = serializers.JSONField(source="sku.specs", read_only=True)
    reward_asset = serializers.SlugRelatedField(slug_field="symbol", read_only=True)
    days_remaining = serializers.IntegerField(read_only=True)
    latest_telemetry = serializers.SerializerMethodField(
        help_text="Latest rig telemetry from allocated rigs (simulated when no real collector)."
    )

    class Meta:
        model = VirtualMiner
        fields = (
            "id",
            "name",
            "sku",
            "sku_name",
            "sku_hardware_class",
            "sku_reference_hardware",
            "sku_image_url",
            "sku_specs",
            "status",
            "algorithm",
            "reward_asset",
            "base_hashrate_ths",
            "bonus_hashrate_ths",
            "effective_hashrate_ths",
            "base_power_w",
            "bonus_power_w",
            "effective_power_w",
            "effective_efficiency_jth",
            "term_periods",
            "billing_period",
            "auto_renew",
            "provisioned_at",
            "started_at",
            "expires_at",
            "days_remaining",
            "uptime_pct",
            "lifetime_epochs",
            "lifetime_net_reward",
            "is_sandbox",
            "created_at",
            "latest_telemetry",
        )

    def get_latest_telemetry(self, obj: VirtualMiner) -> dict | None:
        """Latest telemetry across all allocated rigs, or from sim_state if none allocated."""
        rigs = obj.allocated_rigs.all()
        if rigs.exists():
            latest = (
                RigTelemetry.objects.filter(rig__in=rigs)
                .order_by("-recorded_at")
                .first()
            )
            if latest:
                return RigTelemetrySampleSerializer(latest).data
        # Fall back to rig sim_state for sandbox/preview miners without allocations.
        sim = obj.allocated_rigs.first().sim_state if rigs.exists() else None
        return sim
