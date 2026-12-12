from django.contrib import admin

from .models import Asset, PriceQuote


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = (
        "symbol",
        "chain",
        "status",
        "deposit_enabled",
        "withdraw_enabled",
        "reward_asset",
        "confirmations_required",
        "sort_order",
    )
    list_filter = ("chain", "status", "deposit_enabled", "withdraw_enabled", "reward_asset")
    search_fields = ("symbol", "name", "slug", "contract_address")
    prepopulated_fields = {"slug": ("symbol", "chain")}
    fieldsets = (
        (None, {"fields": ("symbol", "chain", "name", "slug", "decimals", "is_native", "contract_address")}),
        ("Fystack", {"fields": ("fystack_asset_id", "status")}),
        ("Capabilities", {"fields": ("deposit_enabled", "withdraw_enabled", "rent_payment_enabled", "reward_asset")}),
        ("Deposit rules", {"fields": ("confirmations_required", "min_deposit_credit", "dust_threshold")}),
        (
            "Withdrawal rules",
            {"fields": ("min_withdrawal", "max_withdrawal_per_day", "withdrawal_fee_flat", "withdrawal_fee_bps")},
        ),
        ("Valuation", {"fields": ("reference_currency", "last_known_rate", "last_rate_at")}),
        ("Display", {"fields": ("sort_order", "explorer_tx_url_template")}),
    )
    readonly_fields = ("last_known_rate", "last_rate_at", "created_at", "updated_at")


@admin.register(PriceQuote)
class PriceQuoteAdmin(admin.ModelAdmin):
    list_display = ("asset", "currency", "rate", "source", "captured_at", "is_stale_override")
    list_filter = ("currency", "source", "is_stale_override")
    search_fields = ("asset__symbol",)
    date_hierarchy = "captured_at"
    readonly_fields = ("created_at", "updated_at")

    def has_change_permission(self, request, obj=None):
        # Price history is append-only evidence.
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser
