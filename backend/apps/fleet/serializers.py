"""Read-only serializers for fleet transparency endpoints.

These endpoints describe what the operator actually runs. Where no telemetry or
payout evidence exists the view returns an explicit ``data_source`` marker and
empty/zero values rather than substituting nominal figures for real ones.
"""
from rest_framework import serializers

from .models import (
    Facility,
    FleetCapacitySnapshot,
    MiningRig,
    PoolPayout,
    RigStatus,
    RigTelemetry,
)


class FacilitySummarySerializer(serializers.ModelSerializer):
    rig_count = serializers.SerializerMethodField()
    rigs_online = serializers.SerializerMethodField()
    measured_hashrate_ths = serializers.SerializerMethodField()

    class Meta:
        model = Facility
        fields = (
            "id",
            "code",
            "name",
            "country",
            "region",
            "status",
            "capacity_kw",
            "contracted_kw",
            "cooling_type",
            "pue",
            "operational_since",
            "rig_count",
            "rigs_online",
            "measured_hashrate_ths",
        )

    def get_rig_count(self, obj: Facility) -> int:
        return obj.rigs.count()

    def get_rigs_online(self, obj: Facility) -> int:
        return obj.rigs.filter(status=RigStatus.ONLINE).count()

    def get_measured_hashrate_ths(self, obj: Facility) -> str:
        measured = sum((rig.measured_hashrate_ths for rig in obj.rigs.all()), 0)
        return str(measured)


class RigSummarySerializer(serializers.ModelSerializer):
    facility_code = serializers.CharField(source="facility.code", read_only=True)
    facility_name = serializers.CharField(source="facility.name", read_only=True)
    telemetry_available = serializers.SerializerMethodField()

    class Meta:
        model = MiningRig
        fields = (
            "id",
            "name",
            "facility_code",
            "facility_name",
            "make",
            "model",
            "algorithm",
            "nominal_hashrate_ths",
            "measured_hashrate_ths",
            "sellable_hashrate_ths",
            "is_sellable",
            "power_draw_w",
            "efficiency_jth",
            "status",
            "deployed_at",
            "telemetry_available",
        )

    def get_telemetry_available(self, obj: MiningRig) -> bool:
        return obj.telemetry.exists()


class FleetCapacitySnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = FleetCapacitySnapshot
        fields = (
            "algorithm",
            "captured_at",
            "total_nominal_ths",
            "total_measured_ths",
            "sellable_ths",
            "sold_ths",
            "unsold_ths",
            "rigs_total",
            "rigs_online",
            "rigs_degraded",
            "rigs_offline",
            "utilisation_pct",
            "fleet_uptime_pct",
            "over_capacity_ceiling",
        )


class CapacitySummarySerializer(serializers.Serializer):
    data_source = serializers.CharField()
    total_measured_ths = serializers.DecimalField(max_digits=28, decimal_places=6)
    sellable_ths = serializers.DecimalField(max_digits=28, decimal_places=6)
    sold_ths = serializers.DecimalField(max_digits=28, decimal_places=6)
    unsold_ths = serializers.DecimalField(max_digits=28, decimal_places=6)
    utilisation_pct = serializers.DecimalField(max_digits=6, decimal_places=3)
    over_capacity = serializers.BooleanField()
    snapshots = FleetCapacitySnapshotSerializer(many=True)


class FleetStatusResponseSerializer(serializers.Serializer):
    data_source = serializers.CharField()
    generated_at = serializers.DateTimeField()
    telemetry_available = serializers.BooleanField()
    totals = serializers.DictField()
    facilities = FacilitySummarySerializer(many=True)
    rigs = RigSummarySerializer(many=True)
    capacity = CapacitySummarySerializer()


class PoolPayoutSerializer(serializers.ModelSerializer):
    pool = serializers.SlugRelatedField(slug_field="name", read_only=True)
    asset = serializers.SlugRelatedField(slug_field="symbol", read_only=True)
    facility_code = serializers.SerializerMethodField()

    class Meta:
        model = PoolPayout
        fields = (
            "id",
            "pool",
            "asset",
            "facility_code",
            "amount",
            "eur_value",
            "tx_hash",
            "received_at",
            "period_start",
            "period_end",
            "hashrate_contributed_ths",
            "shares_accepted",
            "reconciled",
        )

    def get_facility_code(self, obj: PoolPayout) -> str | None:
        return obj.facility.code if obj.facility_id else None


class PoolPayoutListResponseSerializer(serializers.Serializer):
    data_source = serializers.CharField()
    count = serializers.IntegerField()
    results = PoolPayoutSerializer(many=True)


class RigControlSerializer(serializers.ModelSerializer):
    """Staff-facing rig operating controls.

    Mirrors the Antminer X9 simulator's operating surface: mining profile
    (eco/normal/turbo), fan control (auto/manual/max), manual fan target,
    thermal shutdown threshold, and fault state.

    Collector secrets are never serialized — only whether one is configured.
    """

    telemetry_secret_configured = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = MiningRig
        fields = (
            "id",
            "name",
            "serial_number",
            "algorithm",
            "status",
            "operating_mode",
            "fan_mode",
            "manual_fan_pct",
            "temp_limit_c",
            "fault_state",
            "fault_board",
            "fault_details",
            "fault_injected_at",
            "measured_hashrate_ths",
            "power_draw_w",
            "efficiency_jth",
            "sim_state",
            "collector_url",
            "telemetry_secret_configured",
            "last_collector_at",
            "last_collector_status",
            "last_collector_error",
        )
        read_only_fields = (
            "id",
            "name",
            "serial_number",
            "algorithm",
            "status",
            "measured_hashrate_ths",
            "sim_state",
            "last_collector_at",
            "last_collector_status",
            "last_collector_error",
        )

    def get_telemetry_secret_configured(self, obj: MiningRig) -> bool:
        return bool(obj.telemetry_secret)


class RigTelemetrySampleSerializer(serializers.ModelSerializer):
    """One telemetry sample for chart/history rendering."""

    class Meta:
        model = RigTelemetry
        fields = (
            "id",
            "recorded_at",
            "hashrate_ths",
            "accepted_shares",
            "rejected_shares",
            "stale_shares",
            "temp_board_c",
            "temp_chip_c",
            "power_actual_w",
            "fan_rpm",
            "uptime_seconds",
            "is_mining",
            "source",
            "raw_payload",
        )


class RigTelemetryHistorySerializer(serializers.Serializer):
    rig_id = serializers.CharField()
    rig_name = serializers.CharField()
    count = serializers.IntegerField()
    results = RigTelemetrySampleSerializer(many=True)
    latest = RigTelemetrySampleSerializer(allow_null=True)
