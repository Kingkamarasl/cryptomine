from django.contrib import admin

from .models import (
    AccrualEpoch,
    AccrualRun,
    EarningsDailySummary,
    EpochRewardPool,
    EpochStatus,
    RewardProjection,
    ShortfallEvent,
    ShortfallResolution,
    UserAccrual,
)


class EpochRewardPoolInline(admin.TabularInline):
    model = EpochRewardPool
    extra = 0
    readonly_fields = ("asset", "amount_available", "amount_distributed", "amount_reserved", "eur_value", "settled_at")


class ShortfallEventInline(admin.TabularInline):
    model = ShortfallEvent
    extra = 0
    fields = ("reason", "shortfall_amount", "shortfall_eur", "shortfall_pct", "resolution", "customer_disclosure_published", "detected_at")
    readonly_fields = ("shortfall_amount", "shortfall_eur", "shortfall_pct", "detected_at")
    show_change_link = True


class AccrualRunInline(admin.TabularInline):
    model = AccrualRun
    extra = 0
    fields = ("attempt", "status", "started_at", "finished_at", "accruals_posted", "total_distributed", "triggered_by", "error_detail")
    readonly_fields = fields[0:]
    can_delete = False


@admin.register(AccrualEpoch)
class AccrualEpochAdmin(admin.ModelAdmin):
    """The operational heart of reward distribution.

    Read-only for anything already settled: an epoch that has paid customers is
    a financial record. Corrections are made by voiding accruals and running a
    new epoch, never by editing a settled one.
    """

    list_display = (
        "period_start",
        "algorithm",
        "status",
        "fleet_hashrate_avg_ths",
        "fleet_uptime_pct",
        "gross_pool_payout",
        "electricity_cost",
        "distributable_amount",
        "total_distributed",
        "active_miner_count",
        "settled_at",
    )
    list_filter = ("algorithm", "status", "reward_asset")
    search_fields = ("notes", "error_detail")
    date_hierarchy = "period_start"
    inlines = (EpochRewardPoolInline, ShortfallEventInline, AccrualRunInline)
    readonly_fields = tuple(f.name for f in AccrualEpoch._meta.fields)

    fieldsets = (
        (None, {"fields": ("algorithm", "reward_asset", "period_start", "period_end", "duration_seconds", "status")}),
        (
            "Fleet inputs",
            {
                "fields": (
                    "fleet_hashrate_avg_ths",
                    "fleet_hashrate_nominal_ths",
                    "fleet_uptime_pct",
                    "rigs_online_avg",
                    "network_difficulty_avg",
                    "energy_consumed_kwh",
                )
            },
        ),
        (
            "Real money in",
            {"fields": ("gross_pool_payout", "gross_pool_payout_eur", "pool_fee_deducted", "payout_tx_count", "eur_rate_used")},
        ),
        (
            "Costs",
            {
                "fields": ("electricity_cost", "electricity_cost_currency", "electricity_cost_in_asset", "other_costs_eur"),
                "description": "Deducted before distribution. Netting after the fact distributes money the fleet never earned.",
            },
        ),
        (
            "Distributable",
            {
                "fields": ("platform_fee_bps", "platform_fee_amount", "distributable_amount", "reserved_amount"),
                "description": "distributable_amount is the hard ceiling. The DB constraint epoch_never_over_distributes enforces it.",
            },
        ),
        (
            "Customer aggregates",
            {
                "fields": (
                    "sold_hashrate_avg_ths",
                    "hashrate_seconds_total",
                    "active_miner_count",
                    "accrual_count",
                )
            },
        ),
        (
            "Outcome",
            {
                "fields": (
                    "total_distributed",
                    "total_electricity_deducted",
                    "total_platform_fee_taken",
                    "undistributed_residual",
                )
            },
        ),
        (
            "Settlement",
            {
                "fields": (
                    "closed_at",
                    "settled_at",
                    "settled_by",
                    "settlement_attempts",
                    "error_detail",
                    "notes",
                    "inputs_snapshot",
                )
            },
        ),
    )

    def has_add_permission(self, request):
        # Epochs are opened by the scheduler. A hand-created epoch would let
        # someone distribute rewards with no fleet activity behind them.
        return False

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.status in (EpochStatus.SETTLED, EpochStatus.SHORTFALL):
            return False
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(UserAccrual)
class UserAccrualAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "epoch",
        "user",
        "miner",
        "asset",
        "effective_hashrate_ths",
        "active_seconds",
        "hashrate_share",
        "gross_amount",
        "electricity_deduction",
        "platform_fee_deduction",
        "net_amount",
        "status",
    )
    list_filter = ("status", "asset")
    search_fields = ("user__email", "miner__name", "epoch__algorithm", "idempotency_key")
    autocomplete_fields = ("user", "miner", "epoch")
    readonly_fields = tuple(f.name for f in UserAccrual._meta.fields)
    fieldsets = (
        (None, {"fields": ("epoch", "user", "miner", "asset", "reward_pool", "status", "idempotency_key")}),
        ("Inputs", {"fields": ("effective_hashrate_ths", "active_seconds", "hashrate_seconds", "hashrate_share", "uptime_pct")}),
        (
            "Arithmetic",
            {
                "fields": (
                    "gross_amount",
                    "electricity_deduction",
                    "pool_fee_deduction",
                    "platform_fee_deduction",
                    "other_deduction",
                    "net_amount",
                    "rounding_residual",
                )
            },
        ),
        ("Valuation", {"fields": ("eur_value", "eur_rate_used")}),
        ("Outcome", {"fields": ("posted_at", "ledger_entry", "withheld_reason", "void_reason")}),
        ("Audit", {"fields": ("calculation_trace", "created_at", "updated_at")}),
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ShortfallEvent)
class ShortfallEventAdmin(admin.ModelAdmin):
    """Open shortfalls are the single most important compliance dashboard item.

    An unresolved shortfall means customers were promised output the fleet did
    not produce. Leaving one `open` for days is how a hardware business drifts
    into funding payouts from deposits.
    """

    list_display = (
        "detected_at",
        "epoch",
        "asset",
        "shortfall_amount",
        "shortfall_eur",
        "shortfall_pct",
        "reason",
        "resolution",
        "covered_amount",
        "affected_user_count",
        "customer_disclosure_published",
        "escalated",
    )
    list_filter = ("reason", "resolution", "escalated", "customer_disclosure_published", "asset")
    search_fields = ("detail", "disclosure_text", "epoch__algorithm")
    date_hierarchy = "detected_at"
    readonly_fields = (
        "epoch",
        "asset",
        "expected_distributable",
        "actual_distributable",
        "shortfall_amount",
        "shortfall_eur",
        "shortfall_pct",
        "affected_user_count",
        "affected_miner_count",
        "detected_at",
        "created_at",
        "updated_at",
    )
    fieldsets = (
        (None, {"fields": ("epoch", "asset", "detected_at", "reason", "detail", "escalated")}),
        ("Magnitude", {"fields": ("expected_distributable", "actual_distributable", "shortfall_amount", "shortfall_eur", "shortfall_pct", "affected_user_count", "affected_miner_count")}),
        (
            "Resolution",
            {
                "fields": (
                    "resolution",
                    "covered_amount",
                    "covered_from_account",
                    "covered_ledger_entry",
                    "resolved_at",
                    "resolved_by",
                    "notes",
                )
            },
        ),
        (
            "Customer disclosure",
            {
                "fields": ("customer_disclosure_published", "disclosure_text"),
                "description": "Customers whose payout was reduced must be told, and what they were told is recorded.",
            },
        ),
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        from django.utils import timezone

        if change and "resolution" in form.changed_data and obj.resolution != ShortfallResolution.OPEN:
            if not obj.resolved_at:
                obj.resolved_at = timezone.now()
            if not obj.resolved_by_id:
                obj.resolved_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(RewardProjection)
class RewardProjectionAdmin(admin.ModelAdmin):
    list_display = (
        "computed_at",
        "sku",
        "user",
        "asset",
        "hashrate_ths",
        "projected_daily_net",
        "projected_daily_net_eur",
        "min_daily_net",
        "max_daily_net",
        "confidence",
        "based_on_epochs",
        "is_stale",
    )
    list_filter = ("confidence", "is_stale", "asset", "sku")
    search_fields = ("user__email", "sku__name")
    readonly_fields = tuple(f.name for f in RewardProjection._meta.fields)

    def has_add_permission(self, request):
        # Projections are computed, never hand-authored.
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AccrualRun)
class AccrualRunAdmin(admin.ModelAdmin):
    list_display = (
        "started_at",
        "epoch",
        "attempt",
        "status",
        "accruals_created",
        "accruals_posted",
        "accruals_skipped",
        "total_distributed",
        "residual_unallocated",
        "triggered_by",
        "finished_at",
    )
    list_filter = ("status", "triggered_by")
    search_fields = ("celery_task_id", "error_detail")
    date_hierarchy = "started_at"
    readonly_fields = tuple(f.name for f in AccrualRun._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EpochRewardPool)
class EpochRewardPoolAdmin(admin.ModelAdmin):
    list_display = ("epoch", "asset", "is_primary", "amount_available", "amount_distributed", "amount_reserved", "eur_value", "settled_at")
    list_filter = ("asset", "is_primary")
    readonly_fields = tuple(f.name for f in EpochRewardPool._meta.fields)


@admin.register(EarningsDailySummary)
class EarningsDailySummaryAdmin(admin.ModelAdmin):
    list_display = ("day", "user", "asset", "gross_amount", "platform_fee", "net_amount", "net_eur_value", "active_miners", "avg_uptime_pct")
    list_filter = ("asset",)
    search_fields = ("user__email",)
    date_hierarchy = "day"
    readonly_fields = tuple(f.name for f in EarningsDailySummary._meta.fields)

    def has_add_permission(self, request):
        # Rebuildable from UserAccrual; hand-editing would desync the dashboard.
        return False
