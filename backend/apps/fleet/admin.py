from django.contrib import admin

from .models import (
    ElectricityTariff,
    Facility,
    FleetCapacitySnapshot,
    MaintenanceWindow,
    MiningPool,
    MiningRig,
    NetworkDifficulty,
    PoolPayout,
    RigAssignment,
    RigTelemetry,
)


class MiningRigInline(admin.TabularInline):
    model = MiningRig
    extra = 0
    fields = ("name", "serial_number", "model", "algorithm", "nominal_hashrate_ths", "power_draw_w", "status", "is_sellable")
    show_change_link = True


@admin.register(Facility)
class FacilityAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "country", "status", "capacity_kw", "contracted_kw", "cooling_type", "pue", "rig_count")
    list_filter = ("status", "country", "cooling_type")
    search_fields = ("code", "name", "region", "operator")
    inlines = (MiningRigInline,)
    readonly_fields = ("created_at", "updated_at")

    @admin.display(description="Rigs")
    def rig_count(self, obj) -> int:
        return obj.rigs.count()


@admin.register(MiningRig)
class MiningRigAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "facility",
        "model",
        "algorithm",
        "nominal_hashrate_ths",
        "measured_hashrate_ths",
        "efficiency_jth",
        "power_draw_w",
        "status",
        "is_sellable",
        "sellable_hashrate_ths",
    )
    list_filter = ("status", "algorithm", "facility", "is_sellable", "make", "last_collector_status")
    search_fields = ("name", "serial_number", "model", "management_ip")
    autocomplete_fields = ("facility",)
    readonly_fields = ("measured_hashrate_ths", "created_at", "updated_at", "last_collector_at", "last_collector_status", "last_collector_error")
    list_select_related = ("facility",)
    fieldsets = (
        (None, {"fields": ("facility", "name", "serial_number", "make", "model", "algorithm", "status")}),
        (
            "Performance",
            {"fields": ("nominal_hashrate_ths", "measured_hashrate_ths", "power_draw_w", "efficiency_jth")},
        ),
        (
            "Capacity for sale",
            {
                "fields": ("is_sellable", "sellable_hashrate_ths"),
                "description": "Sellable hashrate is kept below nominal so rig failures do not dilute existing renters.",
            },
        ),
        ("Network & firmware", {"fields": ("management_ip", "firmware_version")}),
        (
            "Telemetry collection",
            {
                "fields": ("collector_url", "telemetry_secret", "last_collector_at", "last_collector_status", "last_collector_error"),
                "description": "collector_url = polled JSON endpoint. telemetry_secret = HMAC secret for the on-rig agent push endpoint. Rigs with a recent real sample are excluded from the simulator.",
            },
        ),
        ("Lifecycle", {"fields": ("purchased_at", "purchase_cost", "purchase_currency", "deployed_at", "retired_at")}),
        ("Notes", {"fields": ("notes",)}),
    )


class RigAssignmentInline(admin.TabularInline):
    model = RigAssignment
    extra = 0
    fields = ("pool", "worker_name", "assigned_at", "released_at", "is_current")


@admin.register(MiningPool)
class MiningPoolAdmin(admin.ModelAdmin):
    list_display = ("name", "algorithm", "stratum_host", "stratum_port", "payout_asset", "fee_bps", "payout_schedule", "ingest_provider", "last_ingest_status", "is_active")
    list_filter = ("algorithm", "is_active", "payout_schedule", "ingest_provider")
    search_fields = ("name", "stratum_host", "payout_address")
    readonly_fields = ("api_key_encrypted", "last_ingest_at", "last_ingest_status", "last_ingest_error", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("name", "algorithm", "stratum_host", "stratum_port", "is_active")}),
        ("Payouts", {"fields": ("payout_asset", "payout_address", "fee_bps", "payout_threshold", "payout_schedule")}),
        (
            "Ingestion",
            {
                "fields": ("ingest_provider", "api_base_url", "api_key_encrypted", "webhook_secret", "last_ingest_at", "last_ingest_status", "last_ingest_error"),
                "description": "generic_api polls api_base_url (Bearer api_key_encrypted). mempool_btc watches payout_address. webhook receives signed pushes at /api/v1/fleet/pools/<id>/payout-webhook/.",
            },
        ),
        ("Notes", {"fields": ("notes",)}),
    )


@admin.register(RigTelemetry)
class RigTelemetryAdmin(admin.ModelAdmin):
    list_display = (
        "recorded_at",
        "rig",
        "hashrate_ths",
        "accepted_shares",
        "rejected_shares",
        "temp_chip_c",
        "power_actual_w",
        "is_mining",
        "source",
    )
    list_filter = ("source", "is_mining", "rig")
    search_fields = ("rig__name", "rig__serial_number")
    date_hierarchy = "recorded_at"
    readonly_fields = tuple(f.name for f in RigTelemetry._meta.fields)

    def has_add_permission(self, request):
        # Telemetry is machine-written evidence.
        return False


@admin.register(PoolPayout)
class PoolPayoutAdmin(admin.ModelAdmin):
    list_display = (
        "received_at",
        "pool",
        "asset",
        "amount",
        "eur_value",
        "hashrate_contributed_ths",
        "reconciled",
        "facility",
        "tx_hash_short",
    )
    list_filter = ("pool", "asset", "reconciled", "facility")
    search_fields = ("tx_hash",)
    date_hierarchy = "received_at"
    readonly_fields = ("eur_value", "eur_rate_used", "ledger_entry", "raw_payload", "created_at", "updated_at")

    @admin.display(description="Tx hash")
    def tx_hash_short(self, obj) -> str:
        return f"{obj.tx_hash[:10]}...{obj.tx_hash[-6:]}" if len(obj.tx_hash) > 18 else obj.tx_hash

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ElectricityTariff)
class ElectricityTariffAdmin(admin.ModelAdmin):
    list_display = ("facility", "cost_per_kwh", "currency", "valid_from", "valid_until", "includes_cooling", "is_active")
    list_filter = ("facility", "currency", "is_active", "includes_cooling")
    list_editable = ("is_active",)


@admin.register(MaintenanceWindow)
class MaintenanceWindowAdmin(admin.ModelAdmin):
    list_display = (
        "started_at",
        "ended_at",
        "category",
        "rig",
        "facility",
        "estimated_hashrate_loss_ths",
        "actual_hashrate_loss_ths",
        "customer_impacting",
    )
    list_filter = ("category", "customer_impacting", "facility")
    search_fields = ("reason", "rig__name", "resolved_by")
    date_hierarchy = "started_at"


@admin.register(NetworkDifficulty)
class NetworkDifficultyAdmin(admin.ModelAdmin):
    list_display = ("captured_at", "algorithm", "coin_symbol", "difficulty", "block_reward", "block_time_seconds", "source")
    list_filter = ("algorithm", "coin_symbol", "source")
    date_hierarchy = "captured_at"
    readonly_fields = tuple(f.name for f in NetworkDifficulty._meta.fields)

    def has_add_permission(self, request):
        return False


@admin.register(FleetCapacitySnapshot)
class FleetCapacitySnapshotAdmin(admin.ModelAdmin):
    """Utilisation watch. `over_capacity_ceiling` is the oversell alarm."""

    list_display = (
        "captured_at",
        "algorithm",
        "total_measured_ths",
        "sellable_ths",
        "sold_ths",
        "utilisation_pct",
        "fleet_uptime_pct",
        "rigs_online",
        "rigs_offline",
        "over_capacity_ceiling",
    )
    list_filter = ("algorithm", "over_capacity_ceiling")
    date_hierarchy = "captured_at"
    readonly_fields = tuple(f.name for f in FleetCapacitySnapshot._meta.fields)

    def has_add_permission(self, request):
        return False
