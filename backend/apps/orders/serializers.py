"""Serializers for the customer orders surface.

Amounts are formatted as plain decimal strings (`format_decimal`), matching the
ledger and wallet APIs. Prices are snapshotted on the order, so the serialized
order is a complete, auditable record of what the customer agreed to pay.
"""
from decimal import Decimal

from rest_framework import serializers

from apps.common.formatting import format_decimal
from apps.pricing.serializers import AssetSerializer

from .models import (
    Order,
    OrderLine,
    OrderPayment,
    PaymentMethod,
    Promotion,
)


class OrderMinerSkuSerializer(serializers.Serializer):
    """Read-only SKU summary for the catalogue."""
    id = serializers.UUIDField(read_only=True)
    slug = serializers.SlugField(read_only=True)
    name = serializers.CharField(read_only=True)
    tier_name = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    algorithm = serializers.CharField(read_only=True)
    base_hashrate_ths = serializers.SerializerMethodField()
    rental_price = serializers.SerializerMethodField()
    billing_period = serializers.CharField(read_only=True)
    min_term_periods = serializers.IntegerField(read_only=True)
    max_term_periods = serializers.IntegerField(read_only=True)
    requires_kyc_tier = serializers.IntegerField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    sort_order = serializers.IntegerField(read_only=True)

    def get_base_hashrate_ths(self, obj) -> str:
        return format_decimal(obj.base_hashrate_ths)

    def get_rental_price(self, obj) -> str:
        return format_decimal(obj.rental_price)


class OrderHardwareModuleSerializer(serializers.Serializer):
    """Read-only module summary for the upgrade shop."""
    id = serializers.UUIDField(read_only=True)
    slug = serializers.SlugField(read_only=True)
    name = serializers.CharField(read_only=True)
    module_type = serializers.CharField(read_only=True)
    price = serializers.SerializerMethodField()
    price_asset = AssetSerializer(read_only=True)
    hashrate_bonus_ths = serializers.SerializerMethodField()
    power_draw_w_delta = serializers.SerializerMethodField()
    max_per_miner = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    sort_order = serializers.IntegerField(read_only=True)

    def get_price(self, obj) -> str:
        return format_decimal(obj.price)

    def get_hashrate_bonus_ths(self, obj) -> str:
        return format_decimal(obj.hashrate_bonus_ths)

    def get_power_draw_w_delta(self, obj) -> str:
        return format_decimal(obj.power_draw_w_delta)


class OrderLineSerializer(serializers.ModelSerializer):
    asset = AssetSerializer(read_only=True)
    unit_price = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()

    class Meta:
        model = OrderLine
        fields = (
            "id", "line_type", "description", "quantity", "unit_price", "amount",
            "asset", "ledger_account_code", "sequence",
        )

    def get_unit_price(self, line: OrderLine) -> str:
        return format_decimal(line.unit_price)

    def get_amount(self, line: OrderLine) -> str:
        return format_decimal(line.amount)


class OrderPaymentSerializer(serializers.ModelSerializer):
    asset = AssetSerializer(read_only=True)
    amount = serializers.SerializerMethodField()
    eur_value = serializers.SerializerMethodField()

    class Meta:
        model = OrderPayment
        fields = (
            "id", "method", "asset", "amount", "eur_value", "status",
            "initiated_at", "settled_at", "failure_reason", "tx_hash",
        )

    def get_amount(self, payment: OrderPayment) -> str:
        return format_decimal(payment.amount)

    def get_eur_value(self, payment: OrderPayment) -> str:
        return format_decimal(payment.eur_value)


class OrderSerializer(serializers.ModelSerializer):
    pay_asset = AssetSerializer(read_only=True)
    subtotal = serializers.SerializerMethodField()
    discount_amount = serializers.SerializerMethodField()
    total_amount = serializers.SerializerMethodField()
    eur_value = serializers.SerializerMethodField()
    lines = OrderLineSerializer(many=True, read_only=True)
    payments = OrderPaymentSerializer(many=True, read_only=True)
    is_payable = serializers.BooleanField(read_only=True)
    is_terminal = serializers.BooleanField(read_only=True)

    class Meta:
        model = Order
        fields = (
            "id", "order_number", "order_type", "status", "is_payable", "is_terminal",
            "sku", "module", "miner", "term_periods", "quantity",
            "subtotal", "discount_amount", "total_amount", "pay_asset", "eur_value",
            "promotion", "promotion_code_snapshot",
            "sku_snapshot", "module_snapshot", "terms_version", "terms_accepted_at",
            "expires_at", "paid_at", "fulfilled_at", "cancelled_at", "cancellation_reason",
            "kyc_tier_at_order", "requested_ip", "request_id", "is_sandbox",
            "lines", "payments",
            "created_at", "updated_at",
        )

    def get_subtotal(self, order: Order) -> str:
        return format_decimal(order.subtotal)

    def get_discount_amount(self, order: Order) -> str:
        return format_decimal(order.discount_amount)

    def get_total_amount(self, order: Order) -> str:
        return format_decimal(order.total_amount)

    def get_eur_value(self, order: Order) -> str:
        return format_decimal(order.eur_value)


class OrderCreateSerializer(serializers.Serializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import OrderType
        self.fields["order_type"] = serializers.ChoiceField(choices=OrderType.choices)

    asset = serializers.SlugField(max_length=64, required=False, allow_blank=True, default="")
    sku = serializers.SlugField(max_length=128, required=False, allow_blank=True, default="")
    module = serializers.SlugField(max_length=128, required=False, allow_blank=True, default="")
    miner = serializers.UUIDField(required=False, allow_null=True, default=None)
    term_periods = serializers.IntegerField(min_value=1, default=1)
    quantity = serializers.IntegerField(min_value=1, default=1)
    amount = serializers.DecimalField(max_digits=38, decimal_places=18, required=False, allow_null=True, default=None)
    promotion_code = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")

    def validate(self, attrs):
        order_type = attrs["order_type"]
        if order_type == "rental" and not attrs.get("sku"):
            raise serializers.ValidationError({"sku": "A rental order requires a SKU."})
        if order_type == "upgrade" and (not attrs.get("module") or not attrs.get("miner")):
            raise serializers.ValidationError(
                {"module": "An upgrade requires a module and miner."}
            )
        if order_type == "top_up":
            if not attrs.get("asset"):
                raise serializers.ValidationError({"asset": "A top-up requires an asset."})
            if not attrs.get("amount") or Decimal(attrs["amount"]) <= 0:
                raise serializers.ValidationError({"amount": "A top-up requires a positive amount."})
        return attrs


class PromotionSerializer(serializers.ModelSerializer):
    discount_value = serializers.SerializerMethodField()
    max_discount_amount = serializers.SerializerMethodField()
    min_order_amount = serializers.SerializerMethodField()

    class Meta:
        model = Promotion
        fields = (
            "id", "code", "name", "description", "discount_type", "discount_value",
            "discount_asset", "max_discount_amount", "applies_to_order_types",
            "applies_to_skus", "applies_to_modules", "min_order_amount",
            "min_order_amount_asset", "requires_kyc_tier", "eligible_countries",
            "valid_from", "valid_until", "max_total_redemptions",
            "max_redemptions_per_user", "total_redemptions", "status", "is_active",
            "is_referral_code", "budget_amount", "budget_spent", "created_at",
        )

    def get_discount_value(self, promo: Promotion) -> str:
        return format_decimal(promo.discount_value)

    def get_max_discount_amount(self, promo: Promotion) -> str:
        return format_decimal(promo.max_discount_amount)

    def get_min_order_amount(self, promo: Promotion) -> str:
        return format_decimal(promo.min_order_amount)


class PromotionValidateSerializer(serializers.Serializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import OrderType
        self.fields["order_type"].choices = OrderType.choices

    code = serializers.CharField(max_length=64)
    order_type = serializers.ChoiceField(choices=[])
    sku = serializers.SlugField(max_length=128, required=False, allow_blank=True, default="")
    amount = serializers.DecimalField(max_digits=38, decimal_places=18)

    def validate_code(self, code):
        return code.strip()


class OrderPaymentCreateSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=PaymentMethod.choices, default=PaymentMethod.WALLET_BALANCE)
