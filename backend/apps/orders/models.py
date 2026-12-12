"""Orders: rentals, upgrades and renewals.

Every money-moving action in the product goes through an `Order`. Rental
purchase, hardware upgrade, term renewal - one path, one idempotency key, one
set of ledger entries. Having a separate "upgrade the miner" code path that
touches balances directly is how a platform ends up with money moved that
nothing in the books explains.

Prices are **snapshotted onto the order** at creation. SKU and module prices
change; a customer who bought at one price must be invoiced at that price, and
a dispute six months later has to be answerable from the order row alone.

`idempotency_key` is unique at the database level. A double-clicked "Rent now"
button, a flaky mobile connection retrying, and a Celery task redelivery all
look identical to the server - without a database-level unique constraint, two
of the three will produce a duplicate charge.
"""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from apps.common.fields import (
    CRYPTO_DECIMAL_PLACES,
    ZERO,
    FiatAmountField,
    UnsignedCryptoAmountField,
)
from apps.common.models import BaseModel

QUANT = Decimal("0." + "0" * CRYPTO_DECIMAL_PLACES)


class OrderType(models.TextChoices):
    RENTAL = "rental", "New miner rental"
    UPGRADE = "upgrade", "Hardware module purchase"
    RENEWAL = "renewal", "Term renewal"
    TOP_UP = "top_up", "Balance top-up"
    REFUND = "refund", "Refund"


class OrderStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    AWAITING_PAYMENT = "awaiting_payment", "Awaiting payment"
    PAYMENT_PENDING = "payment_pending", "Payment in flight"
    PAID = "paid", "Paid, awaiting fulfilment"
    FULFILLED = "fulfilled", "Fulfilled"
    PARTIALLY_REFUNDED = "partially_refunded", "Partially refunded"
    REFUNDED = "refunded", "Fully refunded"
    CANCELLED = "cancelled", "Cancelled"
    FAILED = "failed", "Failed"
    EXPIRED = "expired", "Expired unpaid"


class PaymentMethod(models.TextChoices):
    WALLET_BALANCE = "wallet_balance", "Internal wallet balance"
    ONCHAIN_DEPOSIT = "onchain_deposit", "Direct on-chain payment"


class Order(BaseModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    order_type = models.CharField(max_length=12, choices=OrderType.choices, db_index=True)
    status = models.CharField(max_length=20, choices=OrderStatus.choices, default=OrderStatus.DRAFT, db_index=True)
    order_number = models.CharField(max_length=32, unique=True, help_text="Human-quotable reference, e.g. CM-2026-000123.")

    # What is being bought. Exactly one of these is populated for a simple
    # order; renewals reference both the SKU and the existing miner.
    sku = models.ForeignKey(
        "miners.MinerSku", null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )
    module = models.ForeignKey(
        "miners.HardwareModule", null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )
    miner = models.ForeignKey(
        "miners.VirtualMiner", null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )

    term_periods = models.PositiveSmallIntegerField(default=1)
    quantity = models.PositiveSmallIntegerField(default=1)

    subtotal = UnsignedCryptoAmountField(default=ZERO)
    discount_amount = UnsignedCryptoAmountField(default=ZERO)
    tax_amount = UnsignedCryptoAmountField(default=ZERO, help_text="VAT where applicable. Crypto-for-crypto is often exempt.")
    total_amount = UnsignedCryptoAmountField(default=ZERO)
    pay_asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="orders")
    eur_value = FiatAmountField(default=ZERO, help_text="Valuation at order time, for accounting and thresholds.")

    promotion = models.ForeignKey(
        "orders.Promotion", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders"
    )
    promotion_code_snapshot = models.CharField(max_length=64, blank=True, default="")

    # --- Snapshots ---------------------------------------------------------
    # What the customer was shown and agreed to, frozen at order time.
    sku_snapshot = models.JSONField(default=dict, blank=True, help_text="Name, price, hashrate, fees as displayed.")
    module_snapshot = models.JSONField(default=dict, blank=True)
    terms_version = models.CharField(max_length=32, blank=True, default="")
    terms_accepted_at = models.DateTimeField(null=True, blank=True)

    idempotency_key = models.CharField(max_length=190, unique=True)

    # --- Lifecycle ---------------------------------------------------------
    expires_at = models.DateTimeField(
        null=True, blank=True, help_text="Unpaid orders expire; stock is released back to capacity."
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    fulfilled_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=255, blank=True, default="")

    kyc_tier_at_order = models.PositiveSmallIntegerField(default=0)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default="")
    is_sandbox = models.BooleanField(default=False, help_text="Explore-mode order. No real money moves.")
    notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gte=1), name="order_quantity_positive"),
            models.CheckConstraint(
                condition=models.Q(total_amount__gte=0), name="order_total_non_negative"
            ),
            models.CheckConstraint(
                condition=~models.Q(status="fulfilled") | models.Q(fulfilled_at__isnull=False),
                name="fulfilled_order_has_timestamp",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="order_user_idx"),
            models.Index(fields=["status", "-created_at"], name="order_status_idx"),
            models.Index(fields=["order_type", "-created_at"], name="order_type_idx"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.order_number} {self.order_type} [{self.status}]"

    @property
    def is_payable(self) -> bool:
        return self.status in (OrderStatus.DRAFT, OrderStatus.AWAITING_PAYMENT, OrderStatus.PAYMENT_PENDING)

    @property
    def is_terminal(self) -> bool:
        return self.status in (
            OrderStatus.FULFILLED,
            OrderStatus.CANCELLED,
            OrderStatus.REFUNDED,
            OrderStatus.FAILED,
            OrderStatus.EXPIRED,
        )

    def recalculate_totals(self) -> None:
        """Recompute totals from lines. Call after any line change, before save."""
        subtotal = sum((Decimal(line.amount) for line in self.lines.all()), Decimal("0"))
        self.subtotal = subtotal.quantize(QUANT)
        discount = Decimal(self.discount_amount) if self.discount_amount else Decimal("0")
        net = subtotal - discount
        if net < Decimal("0"):
            net = Decimal("0")
        self.total_amount = (net + Decimal(self.tax_amount or 0)).quantize(QUANT)


class OrderLine(BaseModel):
    """A single priced item within an order.

    Rental orders have one line per term period so that a partial-term refund
    can be computed without reconstructing what was originally bought.
    """

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    line_type = models.CharField(
        max_length=24, default="rental",
        help_text="rental, module, renewal, setup_fee, discount, tax.",
    )
    description = models.CharField(max_length=255)
    quantity = models.PositiveSmallIntegerField(default=1)
    unit_price = UnsignedCryptoAmountField(default=ZERO)
    amount = UnsignedCryptoAmountField(default=ZERO, help_text="unit_price * quantity, after line-level discount.")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="order_lines")

    # Snapshot so the line survives later catalogue changes.
    item_snapshot = models.JSONField(default=dict, blank=True)
    sequence = models.PositiveSmallIntegerField(default=0)
    ledger_account_code = models.CharField(
        max_length=190, blank=True, default="",
        help_text="Revenue/cost account this line posts to, e.g. revenue:rental-fee:EUR.",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["order", "sequence"], name="uniq_order_line_sequence"),
            models.CheckConstraint(condition=models.Q(quantity__gte=1), name="orderline_qty_positive"),
        ]
        ordering = ("order", "sequence")

    def __str__(self) -> str:
        return f"{self.description} x{self.quantity} = {self.amount}"


class OrderPayment(BaseModel):
    """A payment attempt against an order.

    Separate from `Order` because an order can have several attempts - a failed
    balance payment followed by a successful on-chain one - and every attempt
    needs its own ledger trail.
    """

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="order_payments")
    method = models.CharField(max_length=20, choices=PaymentMethod.choices, default=PaymentMethod.WALLET_BALANCE)
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="order_payments")

    amount = UnsignedCryptoAmountField()
    eur_value = FiatAmountField(default=ZERO)
    status = models.CharField(
        max_length=16,
        choices=(
            ("initiated", "Initiated"),
            ("pending", "Pending"),
            ("succeeded", "Succeeded"),
            ("failed", "Failed"),
            ("refunded", "Refunded"),
        ),
        default="initiated",
        db_index=True,
    )

    ledger_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="order_payments"
    )
    deposit = models.ForeignKey(
        "wallets.Deposit", null=True, blank=True, on_delete=models.SET_NULL, related_name="order_payments",
        help_text="Set when paid directly from an on-chain deposit.",
    )
    tx_hash = models.CharField(max_length=190, blank=True, default="")

    failure_reason = models.CharField(max_length=255, blank=True, default="")
    idempotency_key = models.CharField(max_length=190, unique=True)
    initiated_at = models.DateTimeField(default=timezone.now)
    settled_at = models.DateTimeField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="payment_amount_positive")]
        indexes = [models.Index(fields=["order", "-initiated_at"], name="payment_order_idx")]
        ordering = ("-initiated_at",)

    def __str__(self) -> str:
        return f"{self.amount} {self.asset_id} for {self.order_id} [{self.status}]"


class DiscountType(models.TextChoices):
    PERCENTAGE = "percentage", "Percentage off"
    FIXED = "fixed", "Fixed amount off"


class PromotionStatus(models.TextChoices):
    SCHEDULED = "scheduled", "Scheduled"
    ACTIVE = "active", "Active"
    PAUSED = "paused", "Paused"
    EXPIRED = "expired", "Expired"
    EXHAUSTED = "exhausted", "Usage limit reached"


class Promotion(BaseModel):
    """Discount code.

    Constrained deliberately: per-user limits, global limits, SKU scoping, tier
    gating and a validity window. An unbounded referral code on a platform where
    rewards are paid in crypto is a self-funding arbitrage waiting to happen.
    """

    code = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=128)
    description = models.TextField(blank=True, default="")
    discount_type = models.CharField(max_length=12, choices=DiscountType.choices, default=DiscountType.PERCENTAGE)
    discount_value = models.DecimalField(
        max_digits=38, decimal_places=18,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Percentage (0-100) or fixed amount in `discount_asset`.",
    )
    discount_asset = models.ForeignKey(
        "pricing.Asset", null=True, blank=True, on_delete=models.PROTECT, related_name="promotions",
        help_text="Required for fixed discounts.",
    )
    max_discount_amount = UnsignedCryptoAmountField(
        default=ZERO, help_text="Cap on a percentage discount. 0 means uncapped - avoid."
    )

    applies_to_order_types = models.JSONField(default=list, blank=True, help_text="Empty means all types.")
    applies_to_skus = models.ManyToManyField("miners.MinerSku", blank=True, related_name="promotions")
    applies_to_modules = models.ManyToManyField("miners.HardwareModule", blank=True, related_name="promotions")

    min_order_amount = UnsignedCryptoAmountField(default=ZERO)
    min_order_amount_asset = models.ForeignKey(
        "pricing.Asset", null=True, blank=True, on_delete=models.PROTECT, related_name="promotion_minimums"
    )
    requires_kyc_tier = models.PositiveSmallIntegerField(default=0)
    eligible_countries = models.JSONField(default=list, blank=True, help_text="Empty means all non-restricted.")

    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    max_total_redemptions = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)], help_text="NULL means unlimited - avoid."
    )
    max_redemptions_per_user = models.PositiveSmallIntegerField(default=1)
    total_redemptions = models.PositiveIntegerField(default=0)

    status = models.CharField(max_length=12, choices=PromotionStatus.choices, default=PromotionStatus.SCHEDULED)
    is_active = models.BooleanField(default=False, db_index=True)
    is_referral_code = models.BooleanField(
        default=False, help_text="Generated per user rather than authored by marketing."
    )
    owner_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="owned_promotions",
        help_text="Set for personal referral codes.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_promotions"
    )
    budget_amount = UnsignedCryptoAmountField(
        default=ZERO, help_text="Total discount budget. Stops a runaway code."
    )
    budget_spent = UnsignedCryptoAmountField(default=ZERO)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(discount_type="percentage", discount_value__gt=Decimal("100")),
                name="percentage_discount_max_100",
            ),
            models.CheckConstraint(
                condition=~models.Q(discount_type="fixed") | models.Q(discount_asset__isnull=False),
                name="fixed_discount_needs_asset",
            ),
        ]
        indexes = [models.Index(fields=["is_active", "status", "valid_until"], name="promo_lookup_idx")]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.code} ({self.discount_value} {self.discount_type})"

    @property
    def is_currently_valid(self) -> bool:
        if not self.is_active or self.status != PromotionStatus.ACTIVE:
            return False
        now = timezone.now()
        if self.valid_from and now < self.valid_from:
            return False
        if self.valid_until and now > self.valid_until:
            return False
        if self.max_total_redemptions and self.total_redemptions >= self.max_total_redemptions:
            return False
        if self.budget_amount and self.budget_spent >= self.budget_amount:
            return False
        return True


class PromotionRedemption(BaseModel):
    """One use of a promotion by one user. Enforces the per-user cap."""

    promotion = models.ForeignKey(Promotion, on_delete=models.PROTECT, related_name="redemptions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="promotion_redemptions")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="promotion_redemptions")
    discount_applied = UnsignedCryptoAmountField(default=ZERO)
    asset = models.ForeignKey("pricing.Asset", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    redeemed_at = models.DateTimeField(default=timezone.now)
    reversed_at = models.DateTimeField(null=True, blank=True, help_text="Set if the order was cancelled or refunded.")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["promotion", "user", "order"], name="uniq_promotion_redemption"),
        ]
        indexes = [models.Index(fields=["promotion", "user"], name="promo_redeem_user_idx")]
        ordering = ("-redeemed_at",)

    def __str__(self) -> str:
        return f"{self.promotion_id} by {self.user_id} on {self.order_id}"
