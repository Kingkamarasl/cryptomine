from django.contrib import admin
from django.utils import timezone

from .allocations import miner_has_complete_physical_backing

from .models import (
    HardwareModule,
    MinerEvent,
    MinerSku,
    VirtualMiner,
    VirtualMinerModule,
    VirtualMinerStatus,
)


@admin.register(MinerSku)
class MinerSkuAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "tier_name",
        "algorithm",
        "base_hashrate_ths",
        "rental_price",
        "rental_asset",
        "billing_period",
        "reward_mode",
        "platform_fee_bps",
        "sold_count",
        "total_supply",
        "requires_kyc_tier",
        "is_active",
    )
    list_filter = ("algorithm", "billing_period", "reward_mode", "is_active", "is_featured", "requires_kyc_tier")
    search_fields = ("name", "slug", "tier_name", "description")
    prepopulated_fields = {"slug": ("name",)}
    autocomplete_fields = ("reward_asset", "rental_asset")
    readonly_fields = ("sold_count", "sold_hashrate_ths", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("name", "slug", "tier_name", "marketing_summary", "description", "image_url")}),
        ("Mining", {"fields": ("algorithm", "reward_asset", "base_hashrate_ths", "base_power_w", "base_efficiency_jth")}),
        (
            "Pricing",
            {
                "fields": (
                    "rental_asset",
                    "rental_price",
                    "billing_period",
                    "min_term_periods",
                    "max_term_periods",
                    "auto_renew_default",
                )
            },
        ),
        (
            "Reward economics",
            {
                "fields": (
                    "reward_mode",
                    "fixed_daily_reward",
                    "platform_fee_bps",
                    "electricity_fee_bps",
                    "meter_electricity",
                    "pool_fee_passthrough",
                ),
                "description": (
                    "pro_rata_actual distributes the fleet's real payout weighted by contracted hashrate. "
                    "fixed_rate creates a liability the fleet may not cover and should not be used live."
                ),
            },
        ),
        (
            "Capacity",
            {
                "fields": ("total_supply", "sold_count", "sold_hashrate_ths"),
                "description": "Sold hashrate counts against FleetCapacitySnapshot and the oversell guard.",
            },
        ),
        (
            "Eligibility",
            {"fields": ("requires_kyc_tier", "restricted_countries", "is_featured", "is_active", "available_from", "available_until")},
        ),
        ("Display", {"fields": ("specs", "sort_order")}),
    )


@admin.register(HardwareModule)
class HardwareModuleAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "module_type",
        "tier_label",
        "price",
        "price_asset",
        "hashrate_bonus_ths",
        "power_draw_w_delta",
        "efficiency_multiplier",
        "max_per_miner",
        "units_sold",
        "status",
    )
    list_filter = ("module_type", "status", "price_asset")
    search_fields = ("name", "slug", "description")
    prepopulated_fields = {"slug": ("name",)}
    autocomplete_fields = ("price_asset", "requires_module")
    filter_horizontal = ("compatible_skus",)
    readonly_fields = ("units_sold", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("name", "slug", "module_type", "tier_label", "description", "image_url")}),
        (
            "Effect",
            {
                "fields": ("hashrate_bonus_ths", "power_draw_w_delta", "efficiency_multiplier", "stability_bonus_pct"),
                "description": "Hashrate bonus consumes fleet capacity; power delta feeds the electricity deduction.",
            },
        ),
        ("Pricing", {"fields": ("price_asset", "price", "is_one_time_purchase", "lifetime_of_parent")}),
        (
            "Constraints",
            {
                "fields": (
                    "compatible_algorithms",
                    "compatible_skus",
                    "requires_module",
                    "max_per_miner",
                    "max_total_platform",
                    "units_sold",
                )
            },
        ),
        ("Availability", {"fields": ("requires_kyc_tier", "status", "sort_order", "specs")}),
    )


class VirtualMinerModuleInline(admin.TabularInline):
    model = VirtualMinerModule
    extra = 0
    fields = ("module", "quantity", "status", "installed_at", "price_paid", "price_paid_asset", "hashrate_bonus_ths_at_install")
    readonly_fields = ("installed_at", "hashrate_bonus_ths_at_install", "power_delta_w_at_install", "ledger_entry")
    autocomplete_fields = ("module",)


class MinerEventInline(admin.TabularInline):
    model = MinerEvent
    extra = 0
    fields = ("event_type", "description", "actor", "visible_to_customer", "created_at")
    readonly_fields = ("created_at", "data")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(VirtualMiner)
class VirtualMinerAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "user",
        "name",
        "sku",
        "algorithm",
        "status",
        "effective_hashrate_ths",
        "effective_power_w",
        "expires_at",
        "lifetime_net_reward",
        "uptime_pct",
        "is_sandbox",
    )
    list_filter = ("status", "algorithm", "is_sandbox", "auto_renew", "billing_period")
    search_fields = ("user__email", "name", "sku__name")
    autocomplete_fields = ("user", "sku", "reward_asset")
    readonly_fields = (
        "status",
        "base_hashrate_ths",
        "bonus_hashrate_ths",
        "effective_hashrate_ths",
        "base_power_w",
        "bonus_power_w",
        "effective_power_w",
        "effective_efficiency_jth",
        "lifetime_gross_reward",
        "lifetime_electricity_cost",
        "lifetime_platform_fee",
        "lifetime_net_reward",
        "lifetime_epochs",
        "uptime_pct",
        "provisioned_at",
        "started_at",
        "paused_at",
        "total_paused_seconds",
        "sold_hashrate_note",
        "created_at",
        "updated_at",
    )
    inlines = (VirtualMinerModuleInline, MinerEventInline)
    actions = ("suspend_miners", "reactivate_miners")
    filter_horizontal = ("allocated_rigs",)
    fieldsets = (
        (None, {"fields": ("user", "sku", "order", "name", "status", "algorithm", "reward_asset", "is_sandbox")}),
        (
            "Capacity (denormalised - recomputed from installed modules)",
            {
                "fields": (
                    "base_hashrate_ths",
                    "bonus_hashrate_ths",
                    "effective_hashrate_ths",
                    "base_power_w",
                    "bonus_power_w",
                    "effective_power_w",
                    "effective_efficiency_jth",
                )
            },
        ),
        ("Fleet backing", {"fields": ("allocated_rigs", "allocation_note")}),
        (
            "Term",
            {
                "fields": (
                    "term_periods",
                    "billing_period",
                    "auto_renew",
                    "provisioned_at",
                    "started_at",
                    "expires_at",
                    "paused_at",
                    "total_paused_seconds",
                    "terminated_at",
                )
            },
        ),
        (
            "Lifetime performance",
            {
                "fields": (
                    "lifetime_epochs",
                    "lifetime_gross_reward",
                    "lifetime_electricity_cost",
                    "lifetime_platform_fee",
                    "lifetime_net_reward",
                    "uptime_pct",
                )
            },
        ),
        ("Notes", {"fields": ("notes",)}),
    )

    @admin.display(description="")
    def sold_hashrate_note(self, obj) -> str:
        return "Effective hashrate counts against fleet sold capacity."

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user", "sku", "reward_asset")

    @admin.action(description="Suspend selected miners (stops accrual)")
    def suspend_miners(self, request, queryset):
        from .models import MinerEventType

        for miner in queryset.filter(status=VirtualMinerStatus.ACTIVE):
            miner.status = VirtualMinerStatus.SUSPENDED
            miner.save(update_fields=["status", "updated_at"])
            MinerEvent.objects.create(
                miner=miner,
                event_type=MinerEventType.SUSPENDED,
                description="Suspended by staff via admin",
                actor=request.user,
                visible_to_customer=True,
            )
        self.message_user(request, "Selected miners suspended.")

    @admin.action(description="Reactivate selected miners")
    def reactivate_miners(self, request, queryset):
        from .models import MinerEventType

        updated = 0
        for miner in queryset.filter(status=VirtualMinerStatus.SUSPENDED):
            if not miner.expires_at or miner.expires_at < timezone.now():
                continue
            if not miner_has_complete_physical_backing(miner):
                continue
            miner.status = VirtualMinerStatus.ACTIVE
            miner.save(update_fields=["status", "updated_at"])
            MinerEvent.objects.create(
                miner=miner,
                event_type=MinerEventType.RESUMED,
                description="Reactivated by staff via admin",
                actor=request.user,
                visible_to_customer=True,
            )
            updated += 1
        self.message_user(request, f"Reactivated {updated} miners.")

    def has_delete_permission(self, request, obj=None):
        # A miner is a contract with financial history. Terminate, never delete.
        return False


@admin.register(VirtualMinerModule)
class VirtualMinerModuleAdmin(admin.ModelAdmin):
    list_display = ("installed_at", "miner", "module", "quantity", "status", "price_paid", "price_paid_asset", "removed_at")
    list_filter = ("status", "module__module_type")
    search_fields = ("miner__name", "miner__user__email", "module__name")
    autocomplete_fields = ("miner", "module")
    readonly_fields = (
        "hashrate_bonus_ths_at_install",
        "power_delta_w_at_install",
        "efficiency_multiplier_at_install",
        "ledger_entry",
        "created_at",
        "updated_at",
    )


@admin.register(MinerEvent)
class MinerEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "miner", "event_type", "description", "actor", "visible_to_customer")
    list_filter = ("event_type", "visible_to_customer")
    search_fields = ("miner__name", "miner__user__email", "description")
    date_hierarchy = "created_at"
    readonly_fields = tuple(f.name for f in MinerEvent._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
