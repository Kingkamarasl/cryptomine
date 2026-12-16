from django.contrib import admin

from .models import (
    Order,
    OrderLine,
    OrderPayment,
    Promotion,
    PromotionRedemption,
)


class OrderLineInline(admin.TabularInline):
    model = OrderLine
    extra = 0
    fields = ("sequence", "line_type", "description", "quantity", "unit_price", "amount", "asset", "ledger_account_code")
    readonly_fields = ("item_snapshot",)


class OrderPaymentInline(admin.TabularInline):
    model = OrderPayment
    extra = 0
    fields = ("method", "asset", "amount", "status", "initiated_at", "settled_at", "failure_reason", "ledger_entry")
    readonly_fields = ("idempotency_key", "ledger_entry", "tx_hash", "request_id", "created_at")
    can_delete = False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "order_number",
        "created_at",
        "user",
        "order_type",
        "status",
        "total_amount",
        "pay_asset",
        "eur_value",
        "paid_at",
        "fulfilled_at",
        "is_sandbox",
    )
    list_filter = ("order_type", "status", "pay_asset", "is_sandbox")
    search_fields = ("order_number", "user__email", "idempotency_key", "promotion_code_snapshot")
    date_hierarchy = "created_at"
    autocomplete_fields = ("user", "sku", "module", "miner", "pay_asset", "promotion")
    inlines = (OrderLineInline, OrderPaymentInline)
    readonly_fields = (
        "subtotal",
        "discount_amount",
        "tax_amount",
        "total_amount",
        "eur_value",
        "sku_snapshot",
        "module_snapshot",
        "idempotency_key",
        "paid_at",
        "fulfilled_at",
        "cancelled_at",
        "request_id",
        "created_at",
        "updated_at",
    )
    fieldsets = (
        (None, {"fields": ("order_number", "user", "order_type", "status", "is_sandbox")}),
        ("Items", {"fields": ("sku", "module", "miner", "term_periods", "quantity")}),
        (
            "Totals",
            {"fields": ("subtotal", "discount_amount", "tax_amount", "total_amount", "pay_asset", "eur_value")},
        ),
        ("Promotion", {"fields": ("promotion", "promotion_code_snapshot")}),
        (
            "Snapshots (frozen at order time)",
            {"fields": ("sku_snapshot", "module_snapshot", "terms_version", "terms_accepted_at")},
        ),
        (
            "Lifecycle",
            {"fields": ("expires_at", "paid_at", "fulfilled_at", "cancelled_at", "cancellation_reason")},
        ),
        ("Context", {"fields": ("kyc_tier_at_order", "requested_ip", "request_id", "idempotency_key", "notes")}),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user", "pay_asset", "sku", "module")

    def has_delete_permission(self, request, obj=None):
        # Orders are financial records. Cancel or refund; never delete.
        return False


@admin.register(OrderLine)
class OrderLineAdmin(admin.ModelAdmin):
    list_display = ("order", "sequence", "line_type", "description", "quantity", "unit_price", "amount", "asset")
    list_filter = ("line_type", "asset")
    search_fields = ("order__order_number", "description")
    readonly_fields = ("item_snapshot", "created_at", "updated_at")


@admin.register(OrderPayment)
class OrderPaymentAdmin(admin.ModelAdmin):
    list_display = ("initiated_at", "order", "user", "method", "asset", "amount", "status", "settled_at", "failure_reason")
    list_filter = ("method", "status", "asset")
    search_fields = ("order__order_number", "user__email", "tx_hash", "idempotency_key")
    date_hierarchy = "initiated_at"
    readonly_fields = ("created_at", "updated_at", "idempotency_key", "ledger_entry", "request_id")

    def has_delete_permission(self, request, obj=None):
        return False


class PromotionRedemptionInline(admin.TabularInline):
    model = PromotionRedemption
    extra = 0
    fields = ("user", "order", "discount_applied", "asset", "redeemed_at", "reversed_at")
    readonly_fields = ("redeemed_at",)
    can_delete = False


@admin.register(Promotion)
class PromotionAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "name",
        "discount_type",
        "discount_value",
        "status",
        "is_active",
        "total_redemptions",
        "max_total_redemptions",
        "budget_spent",
        "budget_amount",
        "valid_until",
        "is_referral_code",
    )
    list_filter = ("discount_type", "status", "is_active", "is_referral_code", "requires_kyc_tier")
    search_fields = ("code", "name", "owner_user__email")
    autocomplete_fields = ("discount_asset", "min_order_amount_asset", "owner_user", "created_by")
    filter_horizontal = ("applies_to_skus", "applies_to_modules")
    inlines = (PromotionRedemptionInline,)
    readonly_fields = ("total_redemptions", "budget_spent", "created_at", "updated_at")
    date_hierarchy = "created_at"
    fieldsets = (
        (None, {"fields": ("code", "name", "description", "status", "is_active", "is_referral_code", "owner_user", "created_by")}),
        (
            "Discount",
            {"fields": ("discount_type", "discount_value", "discount_asset", "max_discount_amount")},
        ),
        (
            "Scope",
            {
                "fields": (
                    "applies_to_order_types",
                    "applies_to_skus",
                    "applies_to_modules",
                    "min_order_amount",
                    "min_order_amount_asset",
                    "requires_kyc_tier",
                    "eligible_countries",
                )
            },
        ),
        (
            "Limits",
            {
                "fields": (
                    "valid_from",
                    "valid_until",
                    "max_total_redemptions",
                    "max_redemptions_per_user",
                    "total_redemptions",
                    "budget_amount",
                    "budget_spent",
                ),
                "description": "Unlimited codes on a crypto-reward platform are an arbitrage risk. Set both caps.",
            },
        ),
    )


@admin.register(PromotionRedemption)
class PromotionRedemptionAdmin(admin.ModelAdmin):
    list_display = ("redeemed_at", "promotion", "user", "order", "discount_applied", "asset", "reversed_at")
    list_filter = ("promotion",)
    search_fields = ("promotion__code", "user__email", "order__order_number")
    date_hierarchy = "redeemed_at"
    readonly_fields = ("created_at", "updated_at")
