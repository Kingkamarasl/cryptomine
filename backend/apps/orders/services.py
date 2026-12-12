"""Order lifecycle services.

Every money-moving action in the product goes through an `Order`: rental
purchase, hardware module purchase, term renewal and balance top-up. One path,
one idempotency key, one set of ledger entries.

Prices are snapshotted onto the order at creation. An order is paid through the
customer's wallet balance, which posts a balanced journal entry:
Dr customer liability, Cr revenue account. The customer account's
`enforce_non_negative` rejects overdrafts at post time - we never check
balance-then-post outside the entry, because a concurrent debit would race us.

Promotions are validated at creation and snapshotted; the discount is applied
to the order total and recorded on a `PromotionRedemption`.
"""
from __future__ import annotations

import datetime
from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.accounts.models import TierLimit, User
from apps.common.exceptions import (
    DomainError,
    InsufficientBalanceError,
    OrderAlreadyPaidError,
)
from apps.common.platform_settings import maintenance_mode_enabled
from apps.ledger.codes import revenue_code
from apps.ledger.models import (
    QUANT as LEDGER_QUANT,
)
from apps.ledger.models import (
    Account,
    EntryLine,
    EntryType,
    JournalEntry,
    NormalBalance,
    OwnerType,
)
from apps.ledger.services import ensure_user_account
from apps.miners.allocations import (
    activate_order_allocations,
    activate_upgrade_allocations,
    release_order_reservations,
    reserve_order_capacity,
    reserve_upgrade_capacity,
)
from apps.miners.models import (
    BillingPeriod,
    HardwareModule,
    MinerSku,
    ModuleStatus,
    VirtualMiner,
    VirtualMinerModule,
    VirtualMinerStatus,
)
from apps.pricing.models import Asset

from .models import (
    DiscountType,
    Order,
    OrderLine,
    OrderPayment,
    OrderStatus,
    OrderType,
    PaymentMethod,
    Promotion,
    PromotionRedemption,
)


class OrderCreationError(DomainError):
    code = "order_creation_failed"
    default_message = "The order could not be created."


class OrderNotPayableError(DomainError):
    code = "order_not_payable"
    status_code = 409
    default_message = "This order cannot be paid in its current state."


class PromotionInvalidError(DomainError):
    code = "promotion_invalid"
    default_message = "This promotion code cannot be applied to your order."


class CapacityExhaustedError(DomainError):
    code = "capacity_exhausted"
    status_code = 409
    default_message = "No capacity is available for this SKU right now."


def _order_number() -> str:
    return f"CM-{timezone.now():%Y%m%d}-{uuid4().hex[:6].upper()}"


def _tier_limit(user: User) -> TierLimit | None:
    return TierLimit.objects.filter(tier=user.kyc_tier, is_active=True).first()


def _validate_promotion(user: User, promotion: Promotion, order_type: str,
                        sku: MinerSku | None, amount: Decimal) -> None:
    if not promotion.is_currently_valid:
        raise PromotionInvalidError(details={"reason": "promotion_not_valid"})
    # Personal referral codes are bound to their owner: public listing and
    # cross-account redemption would otherwise leak and spend them freely.
    if promotion.owner_user_id is not None and promotion.owner_user_id != user.id:
        raise PromotionInvalidError(details={"reason": "referral_not_owner"})
    if promotion.requires_kyc_tier and user.kyc_tier < promotion.requires_kyc_tier:
        raise PromotionInvalidError(details={"reason": "kyc_tier_too_low"})
    if promotion.eligible_countries and user.country_of_residence not in promotion.eligible_countries:
        raise PromotionInvalidError(details={"reason": "country_not_eligible"})
    if promotion.applies_to_order_types and order_type not in promotion.applies_to_order_types:
        raise PromotionInvalidError(details={"reason": "order_type_not_eligible"})
    # Fail closed: a SKU-scoped promotion whose SKU cannot be determined for
    # this order type is not eligible, rather than silently discounting.
    if promotion.applies_to_skus.exists() and (
        sku is None or not promotion.applies_to_skus.filter(pk=sku.pk).exists()
    ):
        raise PromotionInvalidError(details={"reason": "sku_not_eligible"})
    if promotion.min_order_amount and amount < promotion.min_order_amount:
        raise PromotionInvalidError(details={
            "reason": "minimum_order_not_met",
            "minimum": str(promotion.min_order_amount),
        })
    if promotion.max_redemptions_per_user:
        used = PromotionRedemption.objects.filter(promotion=promotion, user=user).count()
        if used >= promotion.max_redemptions_per_user:
            raise PromotionInvalidError(details={"reason": "per_user_limit_reached"})


def _discount_for(promotion: Promotion, amount: Decimal) -> Decimal:
    """Compute the discount amount, honoring percentage caps."""
    if promotion.discount_type == DiscountType.PERCENTAGE:
        discount = (amount * promotion.discount_value / Decimal("100")).quantize(LEDGER_QUANT)
        if promotion.max_discount_amount and discount > promotion.max_discount_amount:
            discount = promotion.max_discount_amount
        return discount
    return Decimal(promotion.discount_value).quantize(LEDGER_QUANT)


@transaction.atomic
def create_order(
    user: User,
    order_type: str,
    *,
    sku: MinerSku | None = None,
    module: HardwareModule | None = None,
    miner: VirtualMiner | None = None,
    term_periods: int = 1,
    quantity: int = 1,
    amount: Decimal | None = None,
    pay_asset: Asset | None = None,
    promotion_code: str | None = None,
    request_ip: str | None = None,
    request_id: str = "",
    idempotency_key: str | None = None,
) -> tuple[Order, bool]:
    """Create an order and snapshot its prices.

    Returns `(order, created)`. Idempotency is keyed on the caller's idempotency
    key, scoped to the user; a replay returns the existing order.
    """
    now = timezone.now()
    key = f"order:{user.id}:{idempotency_key or uuid4().hex}"[:190]

    existing = Order.objects.filter(idempotency_key=key).first()
    if existing is not None:
        return existing, False

    if maintenance_mode_enabled():
        raise OrderCreationError("New orders are temporarily unavailable (maintenance mode).")

    # --- Resolve what is being bought -------------------------------------
    if order_type == OrderType.RENTAL:
        if sku is None:
            raise OrderCreationError("A rental order requires a SKU.")
        if not sku.is_active:
            raise OrderCreationError("This SKU is not available for rent.")
        # Lock the SKU row so concurrent orders cannot both pass the supply
        # check against the same stale sold_count.
        sku = MinerSku.objects.select_for_update().get(pk=sku.pk)
        if user.kyc_tier < sku.requires_kyc_tier:
            raise OrderCreationError("Your verification tier is too low for this SKU.")
        limit = _tier_limit(user)
        if limit is not None and not limit.rent_enabled:
            raise OrderCreationError("Renting is not enabled for your verification tier.")
        if term_periods < sku.min_term_periods or term_periods > sku.max_term_periods:
            raise OrderCreationError(
                f"Term must be between {sku.min_term_periods} and {sku.max_term_periods} {sku.billing_period}(s)."
            )
        if (user.is_restricted_jurisdiction and sku.restricted_countries
                and user.country_of_residence in sku.restricted_countries):
            raise OrderCreationError("This SKU is not available in your country.")
        if sku.total_supply is not None and sku.sold_count + quantity > sku.total_supply:
            raise CapacityExhaustedError()
        unit_price = sku.price_for_term(term_periods)
        pay_asset = pay_asset or sku.rental_asset
        amount = unit_price * Decimal(quantity)
        sku_snapshot = {
            "id": str(sku.id), "slug": sku.slug, "name": sku.name,
            "algorithm": sku.algorithm, "base_hashrate_ths": str(sku.base_hashrate_ths),
            "rental_price": str(sku.rental_price), "billing_period": sku.billing_period,
        }
        module_snapshot = {}
        description = f"Rent {sku.name} x{quantity} for {term_periods} {sku.billing_period}(s)"
        ledger_account_code = revenue_code("rental-fee", pay_asset.slug)
    elif order_type == OrderType.UPGRADE:
        if module is None or miner is None:
            raise OrderCreationError("An upgrade order requires a module and a miner.")
        if not module.is_compatible_with(miner.sku):
            raise OrderCreationError("This module is not compatible with your miner.")
        if Decimal(module.hashrate_bonus_ths) < 0:
            raise OrderCreationError("An upgrade cannot reduce the miner's contracted hashrate.")
        if miner.user_id != user.id:
            raise OrderCreationError("That miner does not belong to you.")
        limit = _tier_limit(user)
        if limit is not None and not limit.upgrade_enabled:
            raise OrderCreationError("Upgrades are not enabled for your verification tier.")
        if module.status != ModuleStatus.ACTIVE:
            raise OrderCreationError("This module is not available for purchase.")
        if user.kyc_tier < module.requires_kyc_tier:
            raise OrderCreationError("Your verification tier is too low for this module.")
        if miner.status in (VirtualMinerStatus.EXPIRED, VirtualMinerStatus.TERMINATED):
            raise OrderCreationError("This miner is no longer active and cannot be upgraded.")
        if module.max_total_platform is not None and module.units_sold + quantity > module.max_total_platform:
            raise CapacityExhaustedError()
        installed_qty = VirtualMinerModule.objects.filter(
            miner=miner, module=module, status="installed"
        ).aggregate(total=Sum("quantity"))["total"] or 0
        if installed_qty + quantity > module.max_per_miner:
            raise OrderCreationError(f"At most {module.max_per_miner} of this module can be installed per miner.")
        if module.requires_module_id:
            prerequisite = VirtualMinerModule.objects.filter(
                miner=miner, module_id=module.requires_module_id, status="installed"
            ).aggregate(total=Sum("quantity"))["total"] or 0
            if prerequisite < 1:
                raise OrderCreationError("This upgrade requires a prerequisite module that is not installed.")
        unit_price = Decimal(module.price)
        pay_asset = pay_asset or module.price_asset
        amount = unit_price * Decimal(quantity)
        sku_snapshot = {}
        module_snapshot = {
            "id": str(module.id), "slug": module.slug, "name": module.name,
            "module_type": module.module_type, "price": str(module.price),
            "hashrate_bonus_ths": str(module.hashrate_bonus_ths),
            "power_draw_w_delta": str(module.power_draw_w_delta),
            "efficiency_multiplier": str(module.efficiency_multiplier),
        }
        description = f"Upgrade {miner.sku.name} with {module.name} x{quantity}"
        ledger_account_code = revenue_code("module-sale", pay_asset.slug)
    elif order_type == OrderType.RENEWAL:
        if miner is None:
            raise OrderCreationError("A renewal order requires a miner.")
        if miner.user_id != user.id:
            raise OrderCreationError("That miner does not belong to you.")
        if miner.status in (VirtualMinerStatus.EXPIRED, VirtualMinerStatus.TERMINATED):
            raise OrderCreationError("This miner has ended and cannot be renewed.")
        sku = miner.sku
        limit = _tier_limit(user)
        if limit is not None and not limit.rent_enabled:
            raise OrderCreationError("Renting is not enabled for your verification tier.")
        if term_periods < sku.min_term_periods or term_periods > sku.max_term_periods:
            raise OrderCreationError(
                f"Term must be between {sku.min_term_periods} and {sku.max_term_periods} {sku.billing_period}(s)."
            )
        unit_price = sku.price_for_term(term_periods)
        pay_asset = pay_asset or sku.rental_asset
        amount = unit_price * Decimal(quantity)
        sku_snapshot = {
            "id": str(sku.id), "slug": sku.slug, "name": sku.name,
            "rental_price": str(sku.rental_price), "billing_period": sku.billing_period,
        }
        module_snapshot = {}
        description = f"Renew {miner.sku.name} for {term_periods} {sku.billing_period}(s)"
        ledger_account_code = revenue_code("rental-fee", pay_asset.slug)
    elif order_type == OrderType.TOP_UP:
        if amount is None or pay_asset is None:
            raise OrderCreationError("A top-up requires an amount and a pay asset.")
        if amount <= 0:
            raise OrderCreationError("The top-up amount must be positive.")
        sku_snapshot = {}
        module_snapshot = {}
        description = f"Top up balance by {amount} {pay_asset.symbol}"
        ledger_account_code = revenue_code("top-up", pay_asset.slug)
    else:
        raise OrderCreationError(f"Unknown order type: {order_type}")

    amount = Decimal(amount).quantize(LEDGER_QUANT)
    if amount <= 0:
        raise OrderCreationError("The order amount must be positive.")

    # --- Promotion ----------------------------------------------------------
    promotion = None
    discount_amount = Decimal("0")
    if promotion_code:
        try:
            # Lock the promotion row: without it two concurrent orders can both
            # pass the redemption/budget checks against the same stale totals
            # and overspend a limited code. The SKU is locked the same way.
            promotion = Promotion.objects.select_for_update().get(code=promotion_code)
        except Promotion.DoesNotExist:
            raise PromotionInvalidError(details={"reason": "unknown_code"}) from None
        _validate_promotion(user, promotion, order_type, sku, amount)
        discount_amount = _discount_for(promotion, amount)
        if discount_amount > amount:
            discount_amount = amount

    total_amount = (amount - discount_amount).quantize(LEDGER_QUANT)

    order = Order.objects.create(
        order_number=_order_number(),
        user=user,
        order_type=order_type,
        status=OrderStatus.AWAITING_PAYMENT,
        sku=sku,
        module=module,
        miner=miner,
        term_periods=term_periods,
        quantity=quantity,
        subtotal=amount,
        discount_amount=discount_amount,
        total_amount=total_amount,
        pay_asset=pay_asset,
        eur_value=Decimal("0"),
        promotion=promotion,
        promotion_code_snapshot=promotion.code if promotion else "",
        sku_snapshot=sku_snapshot,
        module_snapshot=module_snapshot,
        terms_version=str(getattr(settings, "TOS_VERSION", "")),
        terms_accepted_at=now,
        idempotency_key=key,
        requested_ip=request_ip,
        request_id=request_id[:64],
        expires_at=now + datetime.timedelta(hours=24),
    )

    if order_type == OrderType.RENTAL:
        reserve_order_capacity(order, sku)
    elif order_type == OrderType.UPGRADE:
        reserve_upgrade_capacity(
            order,
            miner,
            Decimal(order.module_snapshot.get("hashrate_bonus_ths", "0")),
            quantity,
        )

    OrderLine.objects.create(
        order=order,
        line_type=order_type,
        description=description,
        quantity=quantity,
        unit_price=unit_price if order_type != OrderType.TOP_UP else Decimal("0"),
        amount=(amount if order_type != OrderType.TOP_UP else total_amount),
        asset=pay_asset,
        ledger_account_code=ledger_account_code,
        item_snapshot={"sku": sku_snapshot, "module": module_snapshot},
        sequence=0,
    )

    if promotion:
        PromotionRedemption.objects.create(
            promotion=promotion,
            user=user,
            order=order,
            discount_applied=discount_amount,
            asset=pay_asset,
        )
        Promotion.objects.filter(pk=promotion.pk).update(
            total_redemptions=F("total_redemptions") + 1,
            budget_spent=F("budget_spent") + discount_amount,
        )

    return order, True


@transaction.atomic
def pay_order_with_balance(order: Order, user: User) -> OrderPayment:
    """Pay an order from the customer's wallet balance.

    Posts a balanced journal entry: Dr customer liability, Cr revenue. The
    customer account's `enforce_non_negative` rejects overdrafts at post time.
    Idempotent on the order: a payment that already succeeded is returned.
    """
    order = Order.objects.select_for_update().get(pk=order.pk)
    existing = OrderPayment.objects.filter(order=order, status="succeeded").first()
    if existing:
        return existing
    if order.status == OrderStatus.PAID:
        raise OrderAlreadyPaidError()
    if not order.is_payable:
        raise OrderNotPayableError(details={"status": order.status, "order_number": order.order_number})

    pay_asset = order.pay_asset
    account = ensure_user_account(user, pay_asset)
    total = Decimal(order.total_amount).quantize(LEDGER_QUANT)
    if Decimal(account.balance_cached) < total:
        raise InsufficientBalanceError(
            details={
                "available": str(account.balance_cached),
                "required": str(total),
                "asset": pay_asset.slug,
            }
        )

    revenue_account, _created = Account.objects.get_or_create(
        code=revenue_code("rental-fee" if order.order_type == OrderType.RENTAL else "platform-fee", pay_asset.slug),
        defaults={
            "name": f"Revenue - {order.order_type} ({pay_asset.symbol})",
            "account_type": "income",
            "owner_type": OwnerType.REVENUE,
            "normal_balance": NormalBalance.CREDIT,
            "asset": pay_asset,
            "is_system": True,
        },
    )

    key = f"order-payment:{order.id}"[:190]
    entry = JournalEntry.objects.filter(idempotency_key=key).first()
    if entry is None:
        entry = JournalEntry.objects.create(
            entry_type=EntryType.RENTAL_FEE,
            description=f"Pay order {order.order_number} ({total} {pay_asset.symbol})",
            idempotency_key=key,
            reference_model="orders.Order",
            reference_id=order.id,
            eur_value=order.eur_value,
        )
        EntryLine.objects.create(
            entry=entry, account=account, asset=pay_asset, amount=total, sequence=0,
            memo=f"Customer balance debited for order {order.order_number}",
        )
        EntryLine.objects.create(
            entry=entry, account=revenue_account, asset=pay_asset, amount=-total, sequence=1,
            memo=f"Revenue from order {order.order_number}",
        )
    entry.post()

    payment = OrderPayment.objects.create(
        order=order,
        user=user,
        method=PaymentMethod.WALLET_BALANCE,
        asset=pay_asset,
        amount=total,
        eur_value=order.eur_value,
        status="succeeded",
        ledger_entry=entry,
        settled_at=timezone.now(),
        idempotency_key=f"order-payment:{order.id}"[:190],
        request_id=order.request_id,
    )

    Order.objects.filter(pk=order.pk).update(
        status=OrderStatus.PAID,
        paid_at=timezone.now(),
        updated_at=timezone.now(),
    )
    order.refresh_from_db()
    return payment


@transaction.atomic
def cancel_order(order: Order, user: User, *, reason: str = "") -> Order:
    """Cancel a draft or unpaid order, or refund a paid one.

    A paid order is reversed through the ledger: Dr revenue, Cr customer
    liability. The promotion redemption is reversed so the code can be reused.
    """
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.is_terminal:
        raise OrderCreationError(f"Order {order.order_number} is already {order.status}.")

    if order.status == OrderStatus.PAID:
        payment = OrderPayment.objects.filter(order=order, status="succeeded").first()
        if payment and payment.ledger_entry_id:
            entry = payment.ledger_entry
            if entry.status == "posted":
                entry.reverse(reason=f"Order cancelled: {reason or 'customer'}")
        Order.objects.filter(pk=order.pk).update(
            status=OrderStatus.REFUNDED,
            cancelled_at=timezone.now(),
            cancellation_reason=reason[:255],
            updated_at=timezone.now(),
        )
        PromotionRedemption.objects.filter(order=order).update(reversed_at=timezone.now())
        release_order_reservations(order, reason=reason or "paid_order_refunded")
        order.refresh_from_db()
        return order

    # Release the physical reservation held while this order awaited payment.
    release_order_reservations(order, reason=reason or "unpaid_order_cancelled")
    Order.objects.filter(pk=order.pk).update(
        status=OrderStatus.CANCELLED,
        cancelled_at=timezone.now(),
        cancellation_reason=reason[:255],
        updated_at=timezone.now(),
    )
    order.refresh_from_db()
    return order


def _billing_delta(billing_period: str, term_periods: int) -> datetime.timedelta:
    days = {
        BillingPeriod.DAY: 1,
        BillingPeriod.WEEK: 7,
        BillingPeriod.MONTH: 30,
        BillingPeriod.YEAR: 365,
    }.get(billing_period, 30)
    return datetime.timedelta(days=days * max(int(term_periods), 1))


@transaction.atomic
def fulfill_order(order: Order) -> Order:
    """Mark a paid order fulfilled and apply its effect atomically.

    Rentals provision one ACTIVE miner per unit with a term-correct expiry;
    upgrades install the module and recompute the miner's effective figures;
    renewals extend the existing miner's term. The order row is locked and
    re-checked inside the transaction, so a double fulfil cannot provision
    twice.
    """
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status != OrderStatus.PAID:
        raise OrderNotPayableError(details={"status": order.status})
    now = timezone.now()

    if order.order_type == OrderType.RENTAL and order.sku:
        sku = MinerSku.objects.select_for_update().get(pk=order.sku.pk)
        expires_at = now + _billing_delta(sku.billing_period, order.term_periods)
        provisioned_miners = []
        for _unit in range(order.quantity):
            provisioned_miners.append(VirtualMiner.objects.create(
                user=order.user,
                sku=sku,
                order=order,
                name=order.sku_snapshot.get("name", ""),
                status=VirtualMinerStatus.ACTIVE,
                algorithm=sku.algorithm,
                reward_asset=sku.reward_asset,
                base_hashrate_ths=sku.base_hashrate_ths,
                base_power_w=sku.base_power_w,
                effective_hashrate_ths=sku.base_hashrate_ths,
                effective_power_w=sku.base_power_w,
                effective_efficiency_jth=sku.base_efficiency_jth,
                term_periods=order.term_periods,
                billing_period=sku.billing_period,
                provisioned_at=now,
                started_at=now,
                expires_at=expires_at,
            ))
        activate_order_allocations(order, provisioned_miners)
        MinerSku.objects.filter(pk=sku.pk).update(sold_count=F("sold_count") + order.quantity)

    elif order.order_type == OrderType.UPGRADE and order.module and order.miner:
        module = HardwareModule.objects.select_for_update().get(pk=order.module.pk)
        miner = VirtualMiner.objects.select_for_update().get(pk=order.miner.pk)
        VirtualMinerModule.objects.create(
            miner=miner,
            module=module,
            order=order,
            quantity=order.quantity,
            price_paid=Decimal(order.module_snapshot.get("price", module.price)),
            price_paid_asset=order.pay_asset,
            hashrate_bonus_ths_at_install=Decimal(
                order.module_snapshot.get("hashrate_bonus_ths", module.hashrate_bonus_ths)
            ),
            power_delta_w_at_install=Decimal(
                order.module_snapshot.get("power_draw_w_delta", module.power_draw_w_delta)
            ),
            efficiency_multiplier_at_install=Decimal(
                order.module_snapshot.get("efficiency_multiplier", module.efficiency_multiplier)
            ),
        )
        HardwareModule.objects.filter(pk=module.pk).update(units_sold=F("units_sold") + order.quantity)
        installed = VirtualMinerModule.objects.filter(miner=miner, status="installed")
        bonus_hashrate = sum(
            (Decimal(m.hashrate_bonus_ths_at_install) * m.quantity for m in installed), Decimal("0")
        )
        bonus_power = sum(
            (Decimal(m.power_delta_w_at_install) * m.quantity for m in installed), Decimal("0")
        )
        miner.bonus_hashrate_ths = bonus_hashrate
        miner.bonus_power_w = bonus_power
        miner.effective_hashrate_ths = Decimal(miner.base_hashrate_ths) + bonus_hashrate
        miner.effective_power_w = Decimal(miner.base_power_w) + bonus_power
        if miner.effective_hashrate_ths > 0:
            miner.effective_efficiency_jth = (
                Decimal(miner.effective_power_w) / Decimal(miner.effective_hashrate_ths)
            ).quantize(Decimal("0.0001"))
        miner.save(
            update_fields=[
                "bonus_hashrate_ths",
                "bonus_power_w",
                "effective_hashrate_ths",
                "effective_power_w",
                "effective_efficiency_jth",
                "updated_at",
            ]
        )
        activate_upgrade_allocations(
            order,
            miner,
            Decimal(order.module_snapshot.get("hashrate_bonus_ths", module.hashrate_bonus_ths)) * order.quantity,
        )

    elif order.order_type == OrderType.RENEWAL and order.miner:
        miner = VirtualMiner.objects.select_for_update().get(pk=order.miner.pk)
        base = miner.expires_at if miner.expires_at and miner.expires_at > now else now
        miner.expires_at = base + _billing_delta(miner.billing_period, order.term_periods)
        miner.term_periods = (miner.term_periods or 0) + order.term_periods
        miner.save(update_fields=["expires_at", "term_periods", "updated_at"])

    Order.objects.filter(pk=order.pk).update(
        status=OrderStatus.FULFILLED,
        fulfilled_at=now,
        updated_at=now,
    )
    order.refresh_from_db()
    return order
