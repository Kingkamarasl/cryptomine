"""Custody services: wallets, deposits, deposit credit and withdrawals.

The ledger is the balance of record. Fystack tells us what arrived on chain; a
confirmed deposit is credited through a balanced journal entry exactly once,
keyed on the provider's idempotency key. A webhook redelivery therefore cannot
double-credit a customer.

Withdrawals are two-phase. The request debits the customer and credits a
withdrawal-payable liability, so funds are visibly held without pretending they
have left the platform. The payable is settled against treasury only when the
provider reports the transaction executed; a failure reverses the hold, and a
failure after broadcast reverses both entries.
"""
from __future__ import annotations

import logging
import uuid
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.accounts.models import TierLimit, User
from apps.common.exceptions import (
    CustodyProviderError,
    DomainError,
    IdempotencyConflictError,
    InsufficientBalanceError,
    KycRequiredError,
    TierLimitExceededError,
    TravelRuleRequiredError,
)
from apps.common.formatting import format_decimal
from apps.common.platform_settings import maintenance_mode_enabled, travel_rule_threshold_eur
from apps.common.validators import validate_address_for_chain
from apps.kyc.models import CaseStatus, VerificationCase
from apps.ledger.codes import revenue_code, treasury_code, withdrawal_payable_code
from apps.ledger.models import (
    QUANT as LEDGER_QUANT,
)
from apps.ledger.models import (
    Account,
    AccountType,
    EntryLine,
    EntryStatus,
    EntryType,
    JournalEntry,
    NormalBalance,
    OwnerType,
)
from apps.ledger.services import ensure_user_account
from apps.pricing.models import Asset, AssetStatus

from .fystack import (
    FystackAPIError,
    FystackClient,
    FystackError,
    FystackNotConfigured,
    FystackUnavailable,
    effective_fystack_config,
)
from .models import (
    CustodyWallet,
    Deposit,
    DepositAddress,
    DepositStatus,
    TravelRuleRecord,
    WalletPurpose,
    WalletStatus,
    Withdrawal,
    WithdrawalAddress,
    WithdrawalStatus,
)

logger = logging.getLogger("apps.wallets.withdrawals")

FIAT_QUANT = Decimal("0.00000001")


class CustodyNotConfiguredError(DomainError):
    code = "custody_not_configured"
    status_code = 503
    default_message = "Custody is not configured, so custody operations are unavailable."


class AssetNotDepositableError(DomainError):
    code = "asset_not_depositable"
    default_message = "This asset cannot accept deposits right now."


class AssetNotWithdrawableError(DomainError):
    code = "asset_not_withdrawable"
    default_message = "This asset cannot be withdrawn right now."


class PricingUnavailableError(DomainError):
    code = "pricing_unavailable"
    status_code = 503
    default_message = "A current price is unavailable, so limits and travel-rule checks cannot be applied."


class WithdrawalLockedError(DomainError):
    code = "withdrawal_locked"
    status_code = 403
    default_message = "Withdrawals are temporarily locked on this account."


class InvalidWithdrawalAmountError(DomainError):
    code = "invalid_withdrawal_amount"
    default_message = "The withdrawal amount is not valid for this asset."


class InvalidWithdrawalAddressError(DomainError):
    code = "invalid_address"
    default_message = "The destination address is not valid for this asset's chain."


class WithdrawalLimitExceededError(DomainError):
    code = "withdrawal_limit_exceeded"
    default_message = "This withdrawal exceeds the asset's daily withdrawal limit."


class AddressNotWhitelistedError(DomainError):
    code = "address_not_whitelisted"
    default_message = "This address is not in your withdrawal address book."


class AddressCoolingDownError(DomainError):
    code = "address_cooling_down"
    default_message = "This address was recently added and cannot be used yet."


def get_fystack_client() -> FystackClient:
    """Factory kept separate so tests can substitute a fake provider."""
    return FystackClient()


def _provider_error(exc: FystackError) -> CustodyProviderError:
    if isinstance(exc, FystackAPIError):
        return CustodyProviderError(
            "The custody provider rejected the request.",
            details={"provider_status": exc.status_code, "provider_message": str(exc)[:255]},
        )
    if isinstance(exc, FystackUnavailable):
        return CustodyProviderError("The custody provider could not be reached. Please try again.")
    return CustodyProviderError(str(exc)[:255])


# --- Wallets ----------------------------------------------------------------


def ensure_user_wallet(user, *, client: FystackClient | None = None) -> CustodyWallet:
    """Return the customer's custody wallet, creating it at Fystack if needed.

    Provisioning is idempotent. The row is locked while the external call is in
    flight so two concurrent requests cannot create two provider wallets.
    """
    fystack_cfg = effective_fystack_config()
    if not fystack_cfg.get("API_KEY") or not fystack_cfg.get("API_SECRET"):
        raise CustodyNotConfiguredError()

    client = client or get_fystack_client()

    wallet, _created = CustodyWallet.objects.get_or_create(
        owner_user=user,
        purpose=WalletPurpose.USER,
        defaults={
            "label": f"user-{user.id}",
            "status": WalletStatus.PENDING,
            "fystack_wallet_type": fystack_cfg.get("USER_WALLET_TYPE", "standard"),
            "fystack_wallet_purpose": "user",
        },
    )
    if wallet.status == WalletStatus.ACTIVE and wallet.fystack_wallet_id:
        return wallet

    failure = ""

    with transaction.atomic():
        wallet = CustodyWallet.objects.select_for_update().get(pk=wallet.pk)
        if wallet.status == WalletStatus.ACTIVE and wallet.fystack_wallet_id:
            return wallet

        # A previous attempt got as far as a provider wallet: ask for its status
        # instead of creating a second one.
        if wallet.fystack_wallet_id:
            try:
                status = client.get_wallet_creation_status(str(wallet.fystack_wallet_id), wallet=wallet).get("status", "")
            except FystackNotConfigured:
                raise CustodyNotConfiguredError() from None
            except FystackError as exc:
                failure = str(exc)
            else:
                wallet.status = WalletStatus.ACTIVE if status == "success" else WalletStatus.PENDING
                if status == "success":
                    wallet.fystack_confirmed_at = timezone.now()
                wallet.error_detail = ""
                wallet.save(update_fields=["status", "fystack_confirmed_at", "error_detail", "updated_at"])
                return wallet
        else:
            try:
                response = client.create_wallet(
                    name=f"CryptoMine user {user.id}"[:120],
                    wallet_type=fystack_cfg.get("USER_WALLET_TYPE", "standard"),
                    wallet_purpose="user",
                    sweep_task_id=fystack_cfg.get("SWEEP_TASK_ID") or None,
                    wallet=wallet,
                    initiated_by=user,
                )
            except FystackNotConfigured:
                raise CustodyNotConfiguredError() from None
            except FystackError as exc:
                failure = str(exc)
            else:
                wallet_id = response.get("wallet_id")
                if not wallet_id:
                    failure = "Fystack create-wallet response contained no wallet_id."
                else:
                    wallet.fystack_wallet_id = wallet_id
                    wallet.raw_create_response = response
                    wallet.fystack_wallet_type = fystack_cfg.get("USER_WALLET_TYPE", "standard")
                    wallet.fystack_wallet_purpose = "user"
                    wallet.error_detail = ""
                    if response.get("status") == "success":
                        wallet.status = WalletStatus.ACTIVE
                        wallet.fystack_confirmed_at = timezone.now()
                    else:
                        wallet.status = WalletStatus.PENDING
                    wallet.save()
                    return wallet

    # The transaction rolled back with the failed status update; record the
    # failure separately so the next attempt can retry.
    CustodyWallet.objects.filter(pk=wallet.pk).update(
        status=WalletStatus.ERROR, error_detail=failure[:2000], updated_at=timezone.now()
    )
    raise CustodyProviderError("Could not create a custody wallet. Please try again later.")


# --- Deposit addresses ------------------------------------------------------


def _asset_is_depositable(asset: Asset) -> bool:
    return (
        asset.status in (AssetStatus.ENABLED, AssetStatus.DEPOSIT_ONLY)
        and asset.deposit_enabled
        and asset.fystack_asset_id is not None
    )


def _tier_limit_for(user) -> TierLimit | None:
    return TierLimit.objects.filter(tier=user.kyc_tier, is_active=True).first()


def get_or_create_deposit_address(
    user, asset: Asset, *, client: FystackClient | None = None
) -> tuple[DepositAddress, bool]:
    """Return a stable deposit address for the user + asset, creating it once."""
    if not _asset_is_depositable(asset):
        raise AssetNotDepositableError(
            details={"asset": asset.slug, "status": asset.status},
        )
    # Seeded tier design: tier 0 has no deposit ability at all. Issuing an
    # address to an unverified user would accept funds we may not credit.
    limit = _tier_limit_for(user)
    if limit is not None and limit.deposit_cap_eur is not None and Decimal(limit.deposit_cap_eur) == 0:
        raise TierLimitExceededError("Deposits are not enabled for your verification tier.")

    client = client or get_fystack_client()
    wallet = ensure_user_wallet(user, client=client)
    if wallet.status != WalletStatus.ACTIVE or not wallet.fystack_wallet_id:
        raise CustodyProviderError("The custody wallet is not active yet. Please try again shortly.")

    existing = DepositAddress.objects.filter(wallet=wallet, asset=asset, is_active=True).first()
    if existing:
        return existing, False

    try:
        response = client.get_deposit_address(
            wallet.fystack_wallet_id,
            asset.fystack_asset_id,
            asset.address_type,
            wallet=wallet,
        )
    except FystackNotConfigured:
        raise CustodyNotConfiguredError() from None
    except FystackError as exc:
        raise _provider_error(exc) from exc

    address = str(response.get("address") or "").strip()
    if not address:
        raise CustodyProviderError("The custody provider returned no deposit address.")

    try:
        with transaction.atomic():
            created = DepositAddress.objects.create(
                wallet=wallet,
                asset=asset,
                address=address,
                address_type=asset.address_type,
                qr_code_url=str(response.get("qr_code") or "")[:512],
                is_active=True,
                is_primary=True,
                raw_response=response,
            )
    except IntegrityError:
        # Another request won the race; return its row.
        existing = DepositAddress.objects.filter(wallet=wallet, asset=asset, is_active=True).first()
        if existing is None:
            raise
        return existing, False

    return created, True


# --- Deposit webhooks -------------------------------------------------------


def _lookup_asset(asset_id) -> Asset | None:
    if not asset_id:
        return None
    try:
        return Asset.objects.filter(fystack_asset_id=asset_id).first()
    except (ValidationError, ValueError):
        return None


def _lookup_wallet(wallet_id) -> CustodyWallet | None:
    if not wallet_id:
        return None
    try:
        return CustodyWallet.objects.filter(fystack_wallet_id=wallet_id).first()
    except (ValidationError, ValueError):
        return None


def _get_or_create_deposit(
    *,
    user,
    wallet: CustodyWallet,
    asset: Asset,
    address: DepositAddress | None,
    tx_hash: str,
    tx_index: int,
    amount: Decimal,
    key: str,
    status: str,
    event_id: str,
) -> tuple[Deposit, bool]:
    deposit = Deposit.objects.filter(idempotency_key=key).first()
    if deposit is None:
        deposit = Deposit.objects.filter(tx_hash=tx_hash, tx_index=tx_index, asset=asset).first()
    if deposit is not None:
        return deposit, False

    defaults = {
        "user": user,
        "wallet": wallet,
        "address": address,
        "asset": asset,
        "tx_hash": tx_hash,
        "tx_index": tx_index,
        "amount": amount,
        "confirmations": asset.confirmations_required if status == DepositStatus.CONFIRMED else 0,
        "confirmations_required": asset.confirmations_required,
        "status": status,
        "first_seen_at": timezone.now(),
        "confirmed_at": timezone.now() if status == DepositStatus.CONFIRMED else None,
        "idempotency_key": key,
        "fystack_event_id": event_id,
        "detected_via": "webhook",
    }
    try:
        with transaction.atomic():
            return Deposit.objects.create(**defaults), True
    except IntegrityError:
        deposit = Deposit.objects.filter(idempotency_key=key).first() or Deposit.objects.filter(
            tx_hash=tx_hash, tx_index=tx_index, asset=asset
        ).first()
        if deposit is None:
            raise
        return deposit, False


def process_webhook_event(event) -> str:
    """Apply one verified webhook envelope. Returns `processed` or `ignored`."""
    envelope = event.payload if isinstance(event.payload, dict) else {}
    data = envelope.get("payload") if isinstance(envelope.get("payload"), dict) else {}
    event_type = event.event_type or envelope.get("event", "")

    if event_type in ("deposit.pending", "deposit.confirmed"):
        return _process_deposit_event(event, data, event_type)
    if event_type in _WITHDRAWAL_EVENT_STATUS:
        return _process_withdrawal_event(event, data, event_type)
    return "ignored"


def _process_deposit_event(event, data: dict, event_type: str) -> str:
    if data.get("direction") not in (None, "in"):
        return "ignored"

    asset = _lookup_asset(data.get("asset_id"))
    wallet = _lookup_wallet(data.get("wallet_id"))
    if asset is None or wallet is None or wallet.owner_user_id is None:
        event.error_detail = "Deposit webhook does not map to a local wallet and asset."
        return "ignored"

    tx_hash = str(data.get("tx_hash") or "").strip()
    if not tx_hash:
        raise ValueError("Deposit webhook is missing tx_hash.")

    try:
        amount = Decimal(str(data.get("amount") or "0"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Deposit webhook has an invalid amount.") from exc
    if amount <= 0:
        event.error_detail = "Deposit amount is not positive."
        return "ignored"

    try:
        tx_index = int(data.get("tx_index") or 0)
    except (TypeError, ValueError):
        tx_index = 0

    address = None
    to_address = str(data.get("to_address") or "").strip()
    if to_address:
        address = DepositAddress.objects.filter(wallet=wallet, asset=asset, address=to_address).first()

    idempotency_key = str(data.get("idempotency_key") or f"{tx_hash}:{tx_index}").strip()
    key = f"fystack:{idempotency_key}"[:190]
    is_confirmed = event_type == "deposit.confirmed"

    deposit, created = _get_or_create_deposit(
        user=wallet.owner_user,
        wallet=wallet,
        asset=asset,
        address=address,
        tx_hash=tx_hash,
        tx_index=tx_index,
        amount=amount,
        key=key,
        status=DepositStatus.CONFIRMED if is_confirmed else DepositStatus.PENDING,
        event_id=event.event_id,
    )

    if not created:
        event.related_object_model = "wallets.Deposit"
        event.related_object_id = deposit.pk

        # Never let a late pending delivery walk a credited deposit backwards.
        if deposit.status in (DepositStatus.CREDITED, DepositStatus.RETURNED, DepositStatus.IGNORED):
            return "processed"

        # A confirmed callback that disagrees with the pending amount is a
        # credit-risk signal, not a correction. Hold it for manual review.
        if is_confirmed and deposit.amount != amount:
            flags = list(deposit.risk_flags or [])
            if "amount_mismatch" not in flags:
                flags.append("amount_mismatch")
            Deposit.objects.filter(pk=deposit.pk).update(
                risk_flags=flags,
                requires_review=True,
                notes="Confirmed amount differs from the detected amount. Not credited automatically.",
                status=DepositStatus.CONFIRMED,
                confirmations=asset.confirmations_required,
                confirmed_at=deposit.confirmed_at or timezone.now(),
                fystack_event_id=event.event_id,
                updated_at=timezone.now(),
            )
            event.error_detail = "Deposit amount mismatch; flagged for review."
            return "processed"

        if is_confirmed and deposit.status in (DepositStatus.DETECTED, DepositStatus.PENDING, DepositStatus.CONFIRMED):
            deposit.status = DepositStatus.CONFIRMED
            deposit.confirmations = asset.confirmations_required
            deposit.confirmed_at = deposit.confirmed_at or timezone.now()
            deposit.fystack_event_id = event.event_id
            deposit.save(update_fields=["status", "confirmations", "confirmed_at", "fystack_event_id", "updated_at"])

    event.related_object_model = "wallets.Deposit"
    event.related_object_id = deposit.pk

    if not is_confirmed:
        return "processed"

    if amount < asset.min_deposit_credit:
        Deposit.objects.filter(pk=deposit.pk).update(
            status=DepositStatus.IGNORED,
            notes=f"Below minimum credit amount {asset.min_deposit_credit} {asset.symbol}.",
            updated_at=timezone.now(),
        )
        event.error_detail = "Deposit below the minimum credit amount."
        return "processed"

    if Deposit.objects.filter(pk=deposit.pk, requires_review=True).exists():
        return "processed"

    credit_deposit(deposit)
    return "processed"


@transaction.atomic
def credit_deposit(deposit: Deposit) -> JournalEntry | None:
    """Post the deposit to the ledger exactly once and mark it credited."""
    deposit = (
        Deposit.objects.select_for_update()
        .select_related("asset", "user", "wallet")
        .get(pk=deposit.pk)
    )
    if deposit.ledger_entry_id:
        return deposit.ledger_entry
    if deposit.status != DepositStatus.CONFIRMED:
        return None
    if deposit.requires_review:
        return None

    asset = deposit.asset
    user_account = ensure_user_account(deposit.user, asset)
    treasury, _created = Account.objects.get_or_create(
        code=treasury_code(asset.slug),
        defaults={
            "name": f"Treasury - {asset.name}",
            "account_type": AccountType.ASSET,
            "owner_type": OwnerType.TREASURY,
            "normal_balance": NormalBalance.DEBIT,
            "asset": asset,
            "is_system": True,
        },
    )

    amount = Decimal(deposit.amount).quantize(LEDGER_QUANT, rounding=ROUND_HALF_UP)
    rate = Decimal(asset.last_known_rate or 0)
    eur_value = (amount * rate).quantize(FIAT_QUANT, rounding=ROUND_HALF_UP)

    # Lifetime tier cap: a credit that would exceed it is held for manual
    # review instead of auto-crediting (on-chain funds are held, not lost).
    limit = _tier_limit_for(deposit.user)
    if limit is not None and limit.deposit_cap_eur is not None and eur_value > 0:
        # The deposit row lock only covers this deposit, so two concurrent
        # sibling credits could read the same lifetime total and both pass the
        # cap. Lock the user row as the per-user mutex (always taken after the
        # deposit row, so the lock order is consistent and deadlock-free).
        User.objects.select_for_update().get(pk=deposit.user_id)
        lifetime_credited = (
            Deposit.objects.filter(user=deposit.user, status=DepositStatus.CREDITED)
            .exclude(pk=deposit.pk)
            .aggregate(total=Sum("eur_value_at_credit"))["total"]
            or Decimal("0")
        )
        if Decimal(lifetime_credited) + eur_value > Decimal(limit.deposit_cap_eur):
            Deposit.objects.filter(pk=deposit.pk).update(requires_review=True, updated_at=timezone.now())
            return None

    entry_key = f"deposit:{deposit.idempotency_key}"[:190]

    entry = JournalEntry.objects.filter(idempotency_key=entry_key).first()
    if entry is None:
        entry = JournalEntry.objects.create(
            entry_type=EntryType.DEPOSIT,
            description=f"Deposit {amount} {asset.symbol} ({deposit.tx_hash[:16]})"[:255],
            idempotency_key=entry_key,
            reference_model="wallets.Deposit",
            reference_id=deposit.pk,
            eur_value=eur_value,
            fx_rate=rate,
            fx_currency=asset.reference_currency,
            metadata={
                "tx_hash": deposit.tx_hash,
                "tx_index": deposit.tx_index,
                "fystack_event_id": deposit.fystack_event_id,
                "wallet_id": str(deposit.wallet_id),
            },
        )
        EntryLine.objects.create(
            entry=entry,
            account=treasury,
            asset=asset,
            amount=amount,
            sequence=0,
            memo="Deposit received",
        )
        EntryLine.objects.create(
            entry=entry,
            account=user_account,
            asset=asset,
            amount=-amount,
            sequence=1,
            memo="Customer deposit credit",
        )

    # Idempotent: an entry already posted is returned untouched. This also
    # completes a draft left behind if a previous attempt crashed mid-post.
    entry.post()

    Deposit.objects.filter(pk=deposit.pk).update(
        ledger_entry=entry,
        status=DepositStatus.CREDITED,
        credited_at=timezone.now(),
        eur_value_at_credit=eur_value,
        confirmations=asset.confirmations_required,
        confirmed_at=deposit.confirmed_at or timezone.now(),
        updated_at=timezone.now(),
    )
    return entry


# --- Withdrawals ------------------------------------------------------------
#
# Lifecycle:
#
#   APPROVED / PENDING_APPROVAL
#       hold posted: Dr customer total, Cr withdrawal-payable amount,
#       Cr treasury network fee, Cr withdrawal-fee revenue platform fee.
#   PROCESSING
#       provider is building/signing; the hold stands.
#   BROADCAST
#       provider executed; settlement posted: Dr payable, Cr treasury.
#   CONFIRMED
#       final on chain.
#   FAILED / REVERSED
#       hold returned. If settlement had already posted, it is reversed first
#       so the books return to exactly their pre-request state.
#
# The provider's X-Idempotency-Key is our withdrawal UUID, stable across every
# retry, so an ambiguous timeout can always be retried without paying twice.


_INACTIVE_WITHDRAWAL_STATUSES = (
    WithdrawalStatus.DRAFT,
    WithdrawalStatus.REJECTED,
    WithdrawalStatus.FAILED,
    WithdrawalStatus.REVERSED,
)

# Provider status -> our status. "APPROVED" is ours alone; the provider uses
# PENDING_APPROVAL until its own policy approvals are collected.
_STATUS_RANK = {
    WithdrawalStatus.PENDING_APPROVAL: 1,
    WithdrawalStatus.APPROVED: 1,
    WithdrawalStatus.PROCESSING: 2,
    WithdrawalStatus.BROADCAST: 3,
    WithdrawalStatus.CONFIRMED: 4,
}

_WITHDRAWAL_EVENT_STATUS = {
    "withdrawal.pending": "PENDING_APPROVAL",
    "withdrawal.funding_gas": "FUNDING_GAS",
    "withdrawal.executed": "EXECUTED",
    "withdrawal.confirmed": "SUCCESS",
    "withdrawal.failed": "FAILED",
    "withdrawal.cancelled": "CANCELLED",
}


def _as_uuid(value) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _asset_is_withdrawable(asset: Asset) -> bool:
    return (
        asset.status in (AssetStatus.ENABLED, AssetStatus.WITHDRAW_ONLY)
        and asset.withdraw_enabled
        and asset.fystack_asset_id is not None
    )


def _same_address(chain: str, left: str, right: str) -> bool:
    # EVM addresses are case-insensitive (checksum casing is cosmetic).
    if chain == "evm":
        return left.lower() == right.lower()
    return left == right


def _originator_details(user: User) -> dict:
    """Use the approved CDD case, falling back to profile fields.

    The KYC case is the identity of record; the User row is a convenience copy.
    A travel-rule record filled from the profile when a verified case exists
    would be weaker evidence than one filled from the reviewed case.
    """
    case = (
        VerificationCase.objects.filter(user=user, status=CaseStatus.APPROVED)
        .order_by("-decided_at", "-created_at")
        .first()
    )
    name = (case.legal_name if case else "").strip() or user.get_full_name().strip()
    if name == user.email:
        name = ""
    country = ((case.country_of_residence if case else "") or user.country_of_residence or "").upper()
    parts = (
        [case.residential_address_line1, case.residential_address_line2, case.residential_city, case.residential_postcode]
        if case
        else []
    )
    return {
        "name": name,
        "country": country,
        "address": ", ".join(part for part in parts if part),
        "dob": case.date_of_birth if case else None,
    }


def _eur_valuation(asset: Asset, amount: Decimal) -> tuple[Decimal, Decimal]:
    rate = Decimal(asset.last_known_rate or 0)
    if rate <= 0:
        # Without a rate the travel-rule threshold and every EUR tier limit are
        # unenforceable. Refusing is the only compliant option.
        raise PricingUnavailableError(details={"asset": asset.slug})
    value = (Decimal(amount) * rate).quantize(FIAT_QUANT, rounding=ROUND_HALF_UP)
    return value, rate


def _used_eur(user: User, since) -> Decimal:
    total = (
        Withdrawal.objects.filter(user=user, requested_at__gte=since)
        .exclude(status__in=_INACTIVE_WITHDRAWAL_STATUSES)
        .aggregate(total=Sum("eur_value"))
        .get("total")
    )
    return Decimal(total or 0)


def _assert_within_limits(user: User, asset: Asset, amount: Decimal, eur_value: Decimal, *, day_start, month_start) -> None:
    limit = TierLimit.objects.filter(tier=user.kyc_tier, is_active=True).first()
    if limit is None or not limit.withdraw_enabled:
        raise TierLimitExceededError("Withdrawals are not enabled for your verification tier.")

    checks = (
        ("single", limit.single_withdraw_limit_eur, Decimal("0")),
        ("daily", limit.daily_withdraw_limit_eur, _used_eur(user, day_start)),
        ("monthly", limit.monthly_withdraw_limit_eur, _used_eur(user, month_start)),
    )
    for label, ceiling, used in checks:
        if ceiling is None:
            continue
        if used + eur_value > Decimal(ceiling):
            raise TierLimitExceededError(
                details={
                    "limit": label,
                    "limit_eur": str(ceiling),
                    "used_eur": str(used),
                    "requested_eur": str(eur_value),
                }
            )

    cap = Decimal(asset.max_withdrawal_per_day or 0)
    if cap > 0:
        used_asset = (
            Withdrawal.objects.filter(user=user, asset=asset, requested_at__gte=day_start)
            .exclude(status__in=_INACTIVE_WITHDRAWAL_STATUSES)
            .aggregate(total=Sum("amount"))
            .get("total")
        ) or Decimal("0")
        if Decimal(used_asset) + amount > cap:
            raise WithdrawalLimitExceededError(
                details={
                    "limit_asset": str(cap),
                    "used_asset": str(used_asset),
                    "requested_asset": str(amount),
                    "asset": asset.slug,
                }
            )


def _platform_account(
    code: str,
    *,
    name: str,
    account_type: str,
    owner_type: str,
    normal_balance: str,
    asset: Asset,
    enforce_non_negative: bool = False,
) -> Account:
    account, _created = Account.objects.get_or_create(
        code=code,
        defaults={
            "name": name,
            "account_type": account_type,
            "owner_type": owner_type,
            "normal_balance": normal_balance,
            "asset": asset,
            "is_system": True,
            "enforce_non_negative": enforce_non_negative,
        },
    )
    return account


def _withdrawal_payable_account(asset: Asset) -> Account:
    return _platform_account(
        withdrawal_payable_code(asset.slug),
        name=f"Withdrawal payable - {asset.name}",
        account_type=AccountType.LIABILITY,
        owner_type=OwnerType.ESCROW,
        normal_balance=NormalBalance.CREDIT,
        asset=asset,
        enforce_non_negative=True,
    )


def _treasury_account(asset: Asset) -> Account:
    return _platform_account(
        treasury_code(asset.slug),
        name=f"Treasury - {asset.name}",
        account_type=AccountType.ASSET,
        owner_type=OwnerType.TREASURY,
        normal_balance=NormalBalance.DEBIT,
        asset=asset,
    )


def _withdrawal_fee_account(asset: Asset) -> Account:
    return _platform_account(
        revenue_code("withdrawal-fee", asset.slug),
        name=f"Revenue - withdrawal fee ({asset.symbol})",
        account_type=AccountType.INCOME,
        owner_type=OwnerType.REVENUE,
        normal_balance=NormalBalance.CREDIT,
        asset=asset,
    )


def _configured_treasury_wallet() -> CustodyWallet | None:
    raw = str(effective_fystack_config().get("TREASURY_WALLET_ID") or "").strip()
    if not raw:
        return None
    wallet_id = _as_uuid(raw)
    if wallet_id is None:
        raise CustodyNotConfiguredError("The configured treasury wallet id is not a UUID.")
    wallet, _created = CustodyWallet.objects.get_or_create(
        fystack_wallet_id=wallet_id,
        defaults={
            "purpose": WalletPurpose.TREASURY,
            "label": "treasury",
            "fystack_wallet_type": "mpc",
            "fystack_wallet_purpose": "general",
            "status": WalletStatus.ACTIVE,
            "fystack_confirmed_at": timezone.now(),
        },
    )
    return wallet


def _withdrawal_source_wallet(user: User, client: FystackClient) -> CustodyWallet:
    """The wallet the provider signs from.

    Deposits are swept from each customer's Hyper wallet into treasury, so a
    payout normally has to come from the treasury wallet, not the now-empty
    deposit wallet. When no treasury is configured (local development and the
    sandbox) the customer's wallet is used.
    """
    wallet = _configured_treasury_wallet()
    if wallet is not None:
        if not wallet.withdrawals_enabled:
            raise AssetNotWithdrawableError("Withdrawals are disabled on the treasury wallet.")
        return wallet

    wallet = ensure_user_wallet(user, client=client)
    if not wallet.withdrawals_enabled:
        raise AssetNotWithdrawableError("Withdrawals are disabled on this wallet.")
    return wallet


def _validate_withdrawal_amount(asset: Asset, amount) -> Decimal:
    try:
        value = Decimal(amount)
    except (TypeError, ValueError) as exc:
        raise InvalidWithdrawalAmountError() from exc
    if not value.is_finite() or value <= 0:
        raise InvalidWithdrawalAmountError()
    unit = asset.smallest_unit
    if value != value.quantize(unit):
        raise InvalidWithdrawalAmountError(
            f"{asset.symbol} supports at most {asset.decimals} decimal places."
        )
    if value < Decimal(asset.min_withdrawal or 0):
        raise InvalidWithdrawalAmountError(
            f"The minimum {asset.symbol} withdrawal is {format_decimal(asset.min_withdrawal)}.",
            details={"min_withdrawal": format_decimal(asset.min_withdrawal)},
        )
    return value.quantize(LEDGER_QUANT)


def _withdrawal_fees(asset: Asset, amount: Decimal) -> tuple[Decimal, Decimal]:
    network_fee = Decimal(asset.withdrawal_fee_flat or 0).quantize(LEDGER_QUANT, rounding=ROUND_UP)
    gross_bps = (amount * Decimal(asset.withdrawal_fee_bps or 0) / Decimal("10000")).quantize(
        asset.smallest_unit, rounding=ROUND_UP
    )
    platform_fee = gross_bps.quantize(LEDGER_QUANT)
    return network_fee, platform_fee


def _find_withdrawal_address(user: User, asset: Asset, destination_address: str) -> WithdrawalAddress | None:
    query = WithdrawalAddress.objects.filter(user=user, asset=asset, is_active=True)
    if asset.chain == "evm":
        return query.filter(address__iexact=destination_address).first()
    return query.filter(address=destination_address).first()


def _ensure_withdrawal_hold(withdrawal: Withdrawal) -> JournalEntry:
    """Post the request-time hold exactly once."""
    if withdrawal.ledger_entry_id:
        return withdrawal.ledger_entry

    asset = withdrawal.asset
    user_account = Account.objects.select_for_update().get(pk=ensure_user_account(withdrawal.user, asset).pk)
    payable = _withdrawal_payable_account(asset)
    treasury = _treasury_account(asset)
    revenue = _withdrawal_fee_account(asset)

    amount = Decimal(withdrawal.amount).quantize(LEDGER_QUANT)
    network_fee = Decimal(withdrawal.network_fee).quantize(LEDGER_QUANT)
    platform_fee = Decimal(withdrawal.platform_fee).quantize(LEDGER_QUANT)
    total = Decimal(withdrawal.total_debited).quantize(LEDGER_QUANT)

    if Decimal(user_account.balance_cached) < total:
        raise InsufficientBalanceError(
            details={
                "available": format_decimal(user_account.balance_cached),
                "required": format_decimal(total),
                "asset": asset.slug,
            }
        )

    entry_key = f"withdrawal-hold:{withdrawal.id}"[:190]
    entry = JournalEntry.objects.filter(idempotency_key=entry_key).first()
    if entry is None:
        entry = JournalEntry.objects.create(
            entry_type=EntryType.WITHDRAWAL,
            description=f"Withdrawal hold {amount} {asset.symbol} -> {withdrawal.destination_address[:16]}"[:255],
            idempotency_key=entry_key,
            reference_model="wallets.Withdrawal",
            reference_id=withdrawal.id,
            eur_value=withdrawal.eur_value,
            fx_rate=Decimal(asset.last_known_rate or 0),
            fx_currency=asset.reference_currency,
            metadata={
                "destination": withdrawal.destination_address,
                "network_fee": str(network_fee),
                "platform_fee": str(platform_fee),
                "idempotency_key": withdrawal.idempotency_key,
            },
        )
        lines = [
            (user_account, total, "Withdrawal hold"),
            (payable, -amount, "Withdrawal payable to recipient"),
        ]
        if network_fee > 0:
            lines.append((treasury, -network_fee, "Network fee retained by treasury"))
        if platform_fee > 0:
            lines.append((revenue, -platform_fee, "Withdrawal fee income"))
        for sequence, (account, line_amount, memo) in enumerate(lines):
            EntryLine.objects.create(
                entry=entry,
                account=account,
                asset=asset,
                amount=line_amount,
                sequence=sequence,
                memo=memo,
            )

    entry.post()
    withdrawal.ledger_entry = entry
    withdrawal.save(update_fields=["ledger_entry", "updated_at"])
    return entry


def _assert_idempotent_match(existing: Withdrawal, user: User, asset: Asset, amount: Decimal, destination_address: str) -> None:
    if (
        existing.user_id != user.id
        or existing.asset_id != asset.id
        or Decimal(existing.amount) != amount
        or not _same_address(asset.chain, existing.destination_address, destination_address)
    ):
        raise IdempotencyConflictError(
            details={"withdrawal_id": str(existing.id)},
        )


@transaction.atomic
def request_withdrawal(
    user: User,
    asset: Asset,
    amount,
    destination_address: str,
    *,
    client_key: str,
    beneficiary: dict | None = None,
    request_ip: str | None = None,
    request_id: str = "",
) -> tuple[Withdrawal, bool]:
    """Validate a withdrawal and post its hold. Returns (withdrawal, created).

    Idempotency is keyed on the caller's `Idempotency-Key`, scoped to the user.
    A replay returns the same withdrawal; a replay with a different payload is
    a conflict, not a second withdrawal.
    """
    client_key = (client_key or "").strip()
    if not client_key:
        raise DomainError("An Idempotency-Key header is required for withdrawals.", code="idempotency_key_required")

    key = f"withdrawal:{user.id}:{client_key}"[:190]
    try:
        amount_value = Decimal(amount)
    except (TypeError, ValueError):
        amount_value = Decimal("0")

    existing = Withdrawal.objects.filter(idempotency_key=key).first()
    if existing is not None:
        _assert_idempotent_match(existing, user, asset, amount_value, destination_address)
        return existing, False

    user = User.objects.select_for_update().get(pk=user.pk)
    now = timezone.now()
    beneficiary = beneficiary or {}

    if not user.can_transact:
        raise KycRequiredError("Your account cannot transact right now.")
    if not user.can_withdraw:
        if user.withdrawal_lock_until and user.withdrawal_lock_until > now:
            raise WithdrawalLockedError(details={"locked_until": user.withdrawal_lock_until.isoformat()})
        raise KycRequiredError("Identity verification at tier 2 is required before withdrawing.")
    if maintenance_mode_enabled():
        raise ValidationError("Withdrawals are temporarily paused by the operator (maintenance mode).")

    if not _asset_is_withdrawable(asset):
        raise AssetNotWithdrawableError(details={"asset": asset.slug, "status": asset.status})

    fystack_cfg = effective_fystack_config()
    if not fystack_cfg.get("API_KEY") or not fystack_cfg.get("API_SECRET"):
        raise CustodyNotConfiguredError()
    treasury_id = str(fystack_cfg.get("TREASURY_WALLET_ID") or "").strip()
    if treasury_id and _as_uuid(treasury_id) is None:
        raise CustodyNotConfiguredError("The configured treasury wallet id is not a UUID.")

    wallet = CustodyWallet.objects.filter(owner_user=user, purpose=WalletPurpose.USER).first()
    if wallet is not None and (not wallet.withdrawals_enabled or wallet.status == WalletStatus.ARCHIVED):
        raise AssetNotWithdrawableError("Withdrawals are disabled on this account's wallet.")

    amount_value = _validate_withdrawal_amount(asset, amount_value)
    try:
        validate_address_for_chain(asset.chain, destination_address)
    except ValidationError as exc:
        raise InvalidWithdrawalAddressError(
            details={"address": list(exc.messages)},
        ) from exc

    address_row = _find_withdrawal_address(user, asset, destination_address)
    if address_row is None or not address_row.is_whitelisted:
        raise AddressNotWhitelistedError(
            details={"asset": asset.slug, "hint": "Add the address and wait for the cooldown before withdrawing."},
        )
    if address_row.cooldown_until and address_row.cooldown_until > now:
        raise AddressCoolingDownError(details={"cooldown_until": address_row.cooldown_until.isoformat()})

    eur_value, _rate = _eur_valuation(asset, amount_value)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)
    _assert_within_limits(user, asset, amount_value, eur_value, day_start=day_start, month_start=month_start)

    network_fee, platform_fee = _withdrawal_fees(asset, amount_value)
    total_debited = (amount_value + network_fee + platform_fee).quantize(LEDGER_QUANT)

    # Runtime-adjustable from /cpanel (PlatformSetting), env value is the fallback.
    threshold = Decimal(str(travel_rule_threshold_eur()))
    vasp_name = str(beneficiary.get("vasp_name") or "").strip()
    travel_rule_required = eur_value >= threshold or bool(vasp_name)
    is_self_hosted = bool(beneficiary.get("is_self_hosted", True)) and not vasp_name
    beneficiary_name = str(beneficiary.get("name") or "").strip()
    originator = _originator_details(user) if travel_rule_required else {}

    if travel_rule_required:
        missing = {}
        if not beneficiary_name:
            missing["beneficiary_name"] = "Required for transfers at or above the travel-rule threshold."
        if not originator.get("name"):
            missing["originator_name"] = "The verified KYC case is missing a legal name."
        if missing:
            raise TravelRuleRequiredError(details=missing)

    # Every withdrawal is held for an identified staff approver, regardless of
    # amount, MFA state or risk score. The hold posts in the same transaction,
    # so funds are secured while a human inspects deposits, mining and earnings
    # against the request in the control panel.
    requires_manual_approval = True
    status = WithdrawalStatus.PENDING_APPROVAL

    defaults = {
        "user": user,
        "asset": asset,
        "address": address_row,
        "destination_address": destination_address,
        "address_type": asset.chain,
        "amount": amount_value,
        "network_fee": network_fee,
        "platform_fee": platform_fee,
        "total_debited": total_debited,
        "eur_value": eur_value,
        "status": status,
        "requested_at": now,
        "approved_at": None,
        "idempotency_key": key,
        "travel_rule_required": travel_rule_required,
        "kyc_tier_at_request": user.kyc_tier,
        "requires_manual_approval": requires_manual_approval,
        "risk_score": user.risk_score,
        "requested_ip": request_ip,
        "request_id": request_id[:64],
    }

    try:
        with transaction.atomic():
            withdrawal = Withdrawal.objects.create(**defaults)
    except IntegrityError:
        existing = Withdrawal.objects.filter(idempotency_key=key).first()
        if existing is None:
            raise
        _assert_idempotent_match(existing, user, asset, amount_value, destination_address)
        return existing, False

    _ensure_withdrawal_hold(withdrawal)

    if travel_rule_required:
        TravelRuleRecord.objects.create(
            withdrawal=withdrawal,
            asset=asset,
            amount=amount_value,
            eur_value=eur_value,
            originator_name=originator["name"][:190],
            originator_address=originator["address"][:255],
            originator_country=originator["country"][:2],
            originator_account=str(user.id),
            originator_dob=originator["dob"],
            beneficiary_name=beneficiary_name[:190],
            beneficiary_account=destination_address[:190],
            beneficiary_address=str(beneficiary.get("address") or "")[:255],
            beneficiary_country=str(beneficiary.get("country") or "").upper()[:2],
            beneficiary_is_self_hosted=is_self_hosted,
            beneficiary_vasp_name=vasp_name[:190],
            beneficiary_vasp_lei=str(beneficiary.get("vasp_lei") or "")[:32],
            beneficiary_vasp_jurisdiction=str(beneficiary.get("vasp_jurisdiction") or "").upper()[:2],
            transfer_purpose=str(beneficiary.get("transfer_purpose") or "")[:64],
            protocol="manual",
            transmission_status="not_applicable" if is_self_hosted else "pending",
            raw_payload={
                "beneficiary_is_self_hosted": is_self_hosted,
                "beneficiary_country": str(beneficiary.get("country") or "").upper()[:2],
                "vasp_name": vasp_name,
            },
        )

    WithdrawalAddress.objects.filter(pk=address_row.pk).update(last_used_at=now, updated_at=now)
    return withdrawal, True


def _record_uncertain_submission(withdrawal: Withdrawal, reason: str) -> None:
    """Keep the hold and make the ambiguity visible to operations.

    A timeout is not a failure: the provider may have accepted the request. The
    withdrawal stays APPROVED and can be resubmitted with the same idempotency
    key. Reversing here would refund a customer whose funds may already be gone.
    """
    note = f"Provider outcome unknown: {reason}"[:2000]
    flags = list(withdrawal.risk_flags or [])
    if "provider_outcome_unknown" not in flags:
        flags.append("provider_outcome_unknown")
    notes = ((withdrawal.notes or "") + "\n" + note).strip()
    Withdrawal.objects.filter(pk=withdrawal.pk).update(
        risk_flags=flags,
        notes=notes[:4000],
        updated_at=timezone.now(),
    )
    withdrawal.notes = notes
    withdrawal.risk_flags = flags


def submit_withdrawal(withdrawal: Withdrawal, *, client: FystackClient | None = None) -> Withdrawal:
    """Send an approved withdrawal to Fystack, safely repeatable.

    The provider call happens outside a transaction: holding a database lock
    across a signing request would block every other writer for the duration of
    a network timeout. The same withdrawal UUID is sent as X-Idempotency-Key on
    every attempt.
    """
    withdrawal = Withdrawal.objects.select_related("asset", "user").get(pk=withdrawal.pk)
    if withdrawal.status != WithdrawalStatus.APPROVED:
        return withdrawal

    asset = withdrawal.asset
    if not _asset_is_withdrawable(asset):
        reverse_withdrawal(withdrawal, reason="Asset is no longer withdrawable.", final_status=WithdrawalStatus.FAILED)
        return Withdrawal.objects.get(pk=withdrawal.pk)

    client = client or get_fystack_client()
    try:
        wallet = _withdrawal_source_wallet(withdrawal.user, client)
    except CustodyNotConfiguredError:
        _record_uncertain_submission(withdrawal, "Custody is not configured; nothing was sent.")
        return Withdrawal.objects.get(pk=withdrawal.pk)
    except DomainError as exc:
        _record_uncertain_submission(withdrawal, f"Wallet unavailable: {exc.message}")
        return Withdrawal.objects.get(pk=withdrawal.pk)

    Withdrawal.objects.filter(pk=withdrawal.pk).update(wallet=wallet, updated_at=timezone.now())

    try:
        response = client.request_withdrawal(
            wallet_id=wallet.fystack_wallet_id,
            asset_id=asset.fystack_asset_id,
            amount=format_decimal(withdrawal.amount),
            recipient_address=withdrawal.destination_address,
            idempotency_key=str(withdrawal.id),
            wallet=wallet,
            initiated_by=withdrawal.user,
        )
    except FystackNotConfigured:
        _record_uncertain_submission(withdrawal, "Custody is not configured; nothing was sent.")
        return Withdrawal.objects.get(pk=withdrawal.pk)
    except FystackAPIError as exc:
        if exc.status_code in (409, 429) or exc.status_code >= 500:
            _record_uncertain_submission(withdrawal, f"Provider returned HTTP {exc.status_code}; outcome unknown.")
            return Withdrawal.objects.get(pk=withdrawal.pk)
        reverse_withdrawal(
            withdrawal,
            reason=f"Provider rejected the request (HTTP {exc.status_code}): {exc}"[:255],
            final_status=WithdrawalStatus.FAILED,
        )
        return Withdrawal.objects.get(pk=withdrawal.pk)
    except FystackUnavailable as exc:
        _record_uncertain_submission(withdrawal, str(exc)[:255])
        return Withdrawal.objects.get(pk=withdrawal.pk)

    body = response.get("withdrawal") if isinstance(response.get("withdrawal"), dict) else response
    provider_id = _as_uuid(body.get("withdrawal_id") or body.get("id"))
    if provider_id is None:
        _record_uncertain_submission(withdrawal, "Provider response contained no withdrawal id.")
        return Withdrawal.objects.get(pk=withdrawal.pk)

    provider_status = str(body.get("status") or "PENDING_APPROVAL").upper()
    Withdrawal.objects.filter(pk=withdrawal.pk).update(
        fystack_withdrawal_id=provider_id,
        approved_at=withdrawal.approved_at or timezone.now(),
        updated_at=timezone.now(),
    )
    withdrawal.refresh_from_db()
    _apply_provider_status(withdrawal, provider_status)
    return Withdrawal.objects.select_related("asset").get(pk=withdrawal.pk)


class SecondApproverRequiredError(DomainError):
    code = "second_approver_required"
    status_code = 409
    default_message = "A different second approver is required before this withdrawal can be submitted."


class WithdrawalNotPendingError(DomainError):
    code = "withdrawal_not_pending"
    status_code = 409
    default_message = "This withdrawal is no longer awaiting approval."


def approve_withdrawal(
    withdrawal: Withdrawal,
    approver: User,
    *,
    client: FystackClient | None = None,
) -> tuple[Withdrawal, bool]:
    """Record one approval; the second distinct approval submits to custody.

    Returns ``(withdrawal, submitted)``. The row is locked and the status is
    re-checked, so two concurrent approvers cannot both count as the same approval.
    """
    with transaction.atomic():
        locked = (
            Withdrawal.objects.select_for_update()
            .select_related("asset", "user")
            .get(pk=withdrawal.pk)
        )
        if locked.status != WithdrawalStatus.PENDING_APPROVAL:
            raise WithdrawalNotPendingError(details={"withdrawal_id": str(locked.pk)})

        now = timezone.now()
        if locked.approved_by_id is None:
            Withdrawal.objects.filter(pk=locked.pk, approved_by__isnull=True).update(
                approved_by=approver,
                approved_at=now,
                updated_at=now,
            )
            locked.refresh_from_db()
            return locked, False

        if locked.approved_by_id == approver.pk:
            raise SecondApproverRequiredError(
                details={"first_approver": approver.email},
            )

        Withdrawal.objects.filter(pk=locked.pk, second_approved_by__isnull=True).update(
            second_approved_by=approver,
            second_approved_at=now,
            status=WithdrawalStatus.APPROVED,
            requires_manual_approval=False,
            updated_at=now,
        )
        locked.refresh_from_db()

    # Provider call deliberately outside the row lock; idempotent on UUID.
    submitted = submit_withdrawal(locked, client=client)
    return submitted, True


def reject_withdrawal(withdrawal: Withdrawal, approver: User, reason: str) -> Withdrawal:
    """Reject a pending withdrawal and release the customer's held funds."""
    reason = (reason or "").strip()
    if not reason:
        raise DomainError("A rejection reason is required.", code="reason_required")

    with transaction.atomic():
        locked = Withdrawal.objects.select_for_update().get(pk=withdrawal.pk)
        if locked.status != WithdrawalStatus.PENDING_APPROVAL:
            raise WithdrawalNotPendingError(details={"withdrawal_id": str(locked.pk)})
        reverse_withdrawal(
            locked,
            reason=f"Rejected by {approver.email}: {reason}"[:255],
            final_status=WithdrawalStatus.REJECTED,
        )
        note = f"Rejected by {approver.email}: {reason}"
        Withdrawal.objects.filter(pk=locked.pk).update(
            rejection_reason=reason[:255],
            notes=((locked.notes or "") + "\n" + note).strip()[:4000],
            updated_at=timezone.now(),
        )
    return Withdrawal.objects.get(pk=withdrawal.pk)


def _advance_status(withdrawal: Withdrawal, new_status: str, **fields) -> None:
    current_rank = _STATUS_RANK.get(withdrawal.status, 0)
    new_rank = _STATUS_RANK.get(new_status, 0)
    if new_rank < current_rank:
        return
    updates = {"status": new_status, "updated_at": timezone.now(), **fields}
    Withdrawal.objects.filter(pk=withdrawal.pk).update(**updates)


def _flag_withdrawal(withdrawal: Withdrawal, flag: str, note: str) -> None:
    flags = list(withdrawal.risk_flags or [])
    if flag not in flags:
        flags.append(flag)
    notes = ((withdrawal.notes or "") + "\n" + note).strip()
    Withdrawal.objects.filter(pk=withdrawal.pk).update(
        risk_flags=flags,
        notes=notes[:4000],
        requires_manual_approval=True,
        updated_at=timezone.now(),
    )
    withdrawal.risk_flags = flags
    withdrawal.notes = notes


def _apply_provider_status(
    withdrawal: Withdrawal,
    provider_status: str,
    *,
    tx_hash: str = "",
    transaction_id=None,
    error_reason: str = "",
    settle: bool = True,
) -> None:
    """Apply a provider status transition without ever walking backwards."""
    provider_status = (provider_status or "").upper()
    if withdrawal.status in (WithdrawalStatus.FAILED, WithdrawalStatus.REVERSED):
        if provider_status in ("EXECUTED", "SUCCESS", "COMPLETED", "CONFIRMED"):
            # Funds were already returned to the customer. If the provider now
            # says the transfer went through, the platform has paid out twice
            # unless the chain transaction is reconciled manually.
            _flag_withdrawal(
                withdrawal,
                "late_provider_success",
                f"Provider reported {provider_status} after the withdrawal was {withdrawal.status}; funds were already released.",
            )
        return
    if withdrawal.status == WithdrawalStatus.CONFIRMED and provider_status not in ("SUCCESS", "COMPLETED", "CONFIRMED"):
        return

    fields = {}
    provider_tx_id = _as_uuid(transaction_id)
    if provider_tx_id is not None and withdrawal.fystack_transaction_id != provider_tx_id:
        fields["fystack_transaction_id"] = provider_tx_id
    if tx_hash:
        fields["tx_hash"] = tx_hash[:190]

    if provider_status in ("PENDING_APPROVAL", "PENDING"):
        _advance_status(withdrawal, WithdrawalStatus.PENDING_APPROVAL, **fields)
    elif provider_status in ("QUEUED", "FUNDING_GAS", "PROCESSING"):
        _advance_status(withdrawal, WithdrawalStatus.PROCESSING, **fields)
    elif provider_status == "EXECUTED":
        fields.setdefault("broadcast_at", withdrawal.broadcast_at or timezone.now())
        _advance_status(withdrawal, WithdrawalStatus.BROADCAST, **fields)
        if settle:
            settle_withdrawal(withdrawal)
    elif provider_status in ("SUCCESS", "COMPLETED", "CONFIRMED"):
        fields.setdefault("broadcast_at", withdrawal.broadcast_at or timezone.now())
        fields.setdefault("confirmed_at", timezone.now())
        _advance_status(withdrawal, WithdrawalStatus.CONFIRMED, **fields)
        if settle:
            settle_withdrawal(withdrawal)
    elif provider_status == "FAILED":
        reverse_withdrawal(
            withdrawal,
            reason=error_reason or "The provider reported the withdrawal as failed.",
            final_status=WithdrawalStatus.FAILED,
        )
    elif provider_status == "CANCELLED":
        reverse_withdrawal(
            withdrawal,
            reason=error_reason or "The withdrawal was cancelled before signing.",
            final_status=WithdrawalStatus.REVERSED,
        )
    else:
        logger.warning("unknown withdrawal provider status=%s withdrawal=%s", provider_status, withdrawal.pk)


@transaction.atomic
def settle_withdrawal(withdrawal: Withdrawal) -> JournalEntry | None:
    """Move the payable to treasury once the transaction has been broadcast."""
    withdrawal = Withdrawal.objects.select_for_update().select_related("asset").get(pk=withdrawal.pk)
    if withdrawal.settlement_entry_id:
        return withdrawal.settlement_entry
    if withdrawal.ledger_entry_id is None:
        return None
    if withdrawal.status in (WithdrawalStatus.FAILED, WithdrawalStatus.REVERSED):
        return None
    if withdrawal.requires_manual_approval:
        # A mismatch or other compliance flag must be reviewed before the
        # payable is settled; a later webhook cannot quietly clear the flag.
        return None

    asset = withdrawal.asset
    payable = _withdrawal_payable_account(asset)
    treasury = _treasury_account(asset)
    amount = Decimal(withdrawal.amount).quantize(LEDGER_QUANT)
    key = f"withdrawal-settlement:{withdrawal.id}"[:190]

    entry = JournalEntry.objects.filter(idempotency_key=key).first()
    if entry is None:
        entry = JournalEntry.objects.create(
            entry_type=EntryType.WITHDRAWAL,
            description=f"Withdrawal broadcast {amount} {asset.symbol} ({withdrawal.tx_hash[:16]})"[:255],
            idempotency_key=key,
            reference_model="wallets.Withdrawal",
            reference_id=withdrawal.id,
            eur_value=withdrawal.eur_value,
            fx_rate=Decimal(asset.last_known_rate or 0),
            fx_currency=asset.reference_currency,
            metadata={
                "tx_hash": withdrawal.tx_hash,
                "fystack_withdrawal_id": str(withdrawal.fystack_withdrawal_id or ""),
                "fystack_transaction_id": str(withdrawal.fystack_transaction_id or ""),
            },
        )
        EntryLine.objects.create(
            entry=entry,
            account=payable,
            asset=asset,
            amount=amount,
            sequence=0,
            memo="Settle withdrawal payable",
        )
        EntryLine.objects.create(
            entry=entry,
            account=treasury,
            asset=asset,
            amount=-amount,
            sequence=1,
            memo="Withdrawal leaves custody",
        )
    entry.post()

    Withdrawal.objects.filter(pk=withdrawal.pk).update(
        settlement_entry=entry,
        updated_at=timezone.now(),
    )
    return entry


@transaction.atomic
def reverse_withdrawal(withdrawal: Withdrawal, *, reason: str, final_status: str = WithdrawalStatus.FAILED) -> None:
    """Return held funds. Reverses a settlement first if one was posted."""
    withdrawal = Withdrawal.objects.select_for_update().select_related("asset").get(pk=withdrawal.pk)
    if withdrawal.reversal_entry_id:
        return

    settlement = withdrawal.settlement_entry
    if settlement is not None and settlement.status == EntryStatus.POSTED:
        settlement.reverse(reason=f"Withdrawal reversed: {reason}"[:255])

    hold = withdrawal.ledger_entry
    reversal = None
    if hold is not None and hold.status == EntryStatus.POSTED:
        reversal = hold.reverse(reason=f"Withdrawal reversed: {reason}"[:255])

    updates = {
        "status": final_status,
        "rejection_reason": (reason or "")[:255],
        "updated_at": timezone.now(),
    }
    if reversal is not None:
        updates["reversal_entry"] = reversal
    Withdrawal.objects.filter(pk=withdrawal.pk).update(**updates)


def _process_withdrawal_event(event, data: dict, event_type: str) -> str:
    provider_status = _WITHDRAWAL_EVENT_STATUS.get(event_type, "")
    if not provider_status:
        return "ignored"

    ids = {
        _as_uuid(data.get("id")),
        _as_uuid(data.get("transaction_id")),
        _as_uuid((data.get("transaction") or {}).get("id")),
    }
    ids.discard(None)
    if not ids:
        event.error_detail = "Withdrawal webhook carries no provider id."
        return "ignored"

    withdrawal = (
        Withdrawal.objects.select_related("asset")
        .filter(Q(fystack_withdrawal_id__in=ids) | Q(fystack_transaction_id__in=ids))
        .first()
    )
    if withdrawal is None:
        event.error_detail = "Withdrawal webhook does not map to a local withdrawal."
        return "ignored"

    wallet = _lookup_wallet(data.get("wallet_id"))
    if wallet is not None and withdrawal.wallet_id and wallet.id != withdrawal.wallet_id:
        event.error_detail = "Withdrawal webhook wallet does not match the withdrawal."
        return "ignored"

    event.related_object_model = "wallets.Withdrawal"
    event.related_object_id = withdrawal.pk

    if withdrawal.status == WithdrawalStatus.CONFIRMED and event_type != "withdrawal.confirmed":
        return "processed"
    if withdrawal.status in (WithdrawalStatus.FAILED, WithdrawalStatus.REVERSED) and event_type != "withdrawal.confirmed":
        return "processed"

    payload_withdrawal_id = _as_uuid(data.get("id"))
    if payload_withdrawal_id and withdrawal.fystack_withdrawal_id != payload_withdrawal_id:
        Withdrawal.objects.filter(pk=withdrawal.pk).update(
            fystack_withdrawal_id=payload_withdrawal_id, updated_at=timezone.now()
        )

    transaction = data.get("transaction") if isinstance(data.get("transaction"), dict) else {}
    tx_hash = str(transaction.get("tx_hash") or data.get("tx_hash") or "")
    error_reason = str(data.get("error_reason") or transaction.get("failed_reason") or "")

    settle = True
    if event_type in ("withdrawal.executed", "withdrawal.confirmed"):
        try:
            event_amount = Decimal(str(data.get("amount") or "0"))
        except (TypeError, ValueError):
            event_amount = Decimal("0")
        if event_amount > 0 and event_amount != Decimal(withdrawal.amount):
            _flag_withdrawal(
                withdrawal,
                "amount_mismatch",
                f"Provider amount {event_amount} differs from requested {withdrawal.amount}; settlement held.",
            )
            settle = False

        recipient = str(data.get("recipient_address") or "")
        if recipient and not _same_address(withdrawal.asset.chain, recipient, withdrawal.destination_address):
            _flag_withdrawal(
                withdrawal,
                "address_mismatch",
                "Provider recipient address differs from the requested address; settlement held.",
            )
            settle = False

    _apply_provider_status(
        withdrawal,
        provider_status,
        tx_hash=tx_hash,
        transaction_id=data.get("transaction_id") or transaction.get("id"),
        error_reason=error_reason,
        settle=settle,
    )
    return "processed"
