"""Custody balance synchronisation, deposit sweeps and reconciliation.

Fystack is configured with a sweep task on each user wallet. This module does
not invent a provider sweep endpoint: it records provider balances, repairs
ledger cache drift from posted lines, and infers a sweep only when a configured
auto-sweep wallet's provider balance has fallen by whole credited deposits.
Custody variances are reported for investigation and never silently journalled.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.ledger.models import Account, EntryStatus, NormalBalance
from apps.pricing.models import Asset

from .fystack import FystackError, FystackNotConfigured, effective_fystack_config
from .models import (
    CustodyWallet,
    Deposit,
    DepositStatus,
    WalletBalanceSnapshot,
    WalletPurpose,
    WalletStatus,
)
from .services import credit_deposit, get_fystack_client

logger = logging.getLogger("apps.wallets.reconciliation")

LEDGER_QUANT = Decimal("0." + "0" * 18)
FIAT_QUANT = Decimal("0.00000001")
ZERO = Decimal("0")


def _decimal(value, default=ZERO) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)
    return amount if amount.is_finite() else Decimal(default)


def _quantize(amount: Decimal) -> Decimal:
    return amount.quantize(LEDGER_QUANT, rounding=ROUND_HALF_UP)


def _parse_datetime(value):
    if value is None or isinstance(value, timezone.datetime):
        return value
    try:
        return timezone.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _lookup_asset(item: dict) -> Asset | None:
    asset_id = item.get("asset_id") or item.get("fystack_asset_id") or item.get("id")
    if asset_id:
        try:
            asset = Asset.objects.filter(fystack_asset_id=asset_id).first()
        except (ValueError, TypeError):
            asset = None
        if asset is not None:
            return asset

    symbol = str(item.get("symbol") or item.get("ticker") or "").strip().upper()
    if not symbol:
        return None
    chain = str(
        item.get("chain") or item.get("chain_type") or item.get("address_type") or item.get("network") or ""
    ).strip().lower()
    candidates = Asset.objects.filter(symbol__iexact=symbol, fystack_asset_id__isnull=False)
    if chain:
        candidates = candidates.filter(chain__iexact=chain)
    if candidates.count() == 1:
        return candidates.first()
    return None


def _balance_values(item: dict) -> tuple[Decimal, Decimal]:
    def first_value(*keys):
        for key in keys:
            if item.get(key) not in (None, ""):
                return _decimal(item.get(key))
        return None

    unconfirmed = first_value("unconfirmed_balance", "pending_balance", "unconfirmed") or ZERO
    total = first_value("total_balance", "balance")
    confirmed = first_value(
        "confirmed_balance",
        "confirmed",
        "available_balance",
        "available",
        "amount",
    )
    if confirmed is None:
        confirmed = max((total or ZERO) - unconfirmed, ZERO)
    return _quantize(max(confirmed, ZERO)), _quantize(max(unconfirmed, ZERO))


def sync_wallet_balances(client=None, *, snapshot_at=None, wallet_ids=None) -> dict:
    """Fetch every active provider wallet balance and persist one snapshot set."""

    client = client or get_fystack_client()
    if getattr(client, "configured", True) is False:
        raise FystackNotConfigured("Fystack API credentials are not configured.")

    taken_at = _parse_datetime(snapshot_at) or timezone.now()
    wallets = CustodyWallet.objects.filter(
        status=WalletStatus.ACTIVE,
        fystack_wallet_id__isnull=False,
    ).order_by("purpose", "created_at")
    if wallet_ids:
        wallets = wallets.filter(pk__in=wallet_ids)

    summary = {
        "snapshot_at": taken_at.isoformat(),
        "wallets_synced": 0,
        "snapshots_created": 0,
        "items_skipped": 0,
        "errors": [],
    }

    for wallet in wallets.iterator():
        try:
            balances = client.get_wallet_balances(str(wallet.fystack_wallet_id), wallet=wallet)
        except FystackNotConfigured:
            raise
        except FystackError as exc:
            logger.warning("wallet_balance_sync_failed wallet=%s error=%s", wallet.pk, exc)
            summary["errors"].append({"wallet_id": str(wallet.pk), "error": str(exc)[:255]})
            continue

        created_for_wallet = 0
        for item in balances or []:
            if not isinstance(item, dict):
                summary["items_skipped"] += 1
                continue
            asset = _lookup_asset(item)
            if asset is None:
                summary["items_skipped"] += 1
                continue
            confirmed, unconfirmed = _balance_values(item)
            eur_value = (confirmed * _decimal(asset.last_known_rate)).quantize(
                FIAT_QUANT, rounding=ROUND_HALF_UP
            )
            _snapshot, created = WalletBalanceSnapshot.objects.get_or_create(
                wallet=wallet,
                asset=asset,
                snapshot_at=taken_at,
                defaults={
                    "confirmed_balance": confirmed,
                    "unconfirmed_balance": unconfirmed,
                    "eur_value": eur_value,
                    "source": "fystack_balances",
                },
            )
            created_for_wallet += 1
            summary["snapshots_created"] += int(created)

        wallet.last_balance_sync_at = taken_at
        wallet.save(update_fields=["last_balance_sync_at", "updated_at"])
        summary["wallets_synced"] += 1
        logger.info(
            "wallet_balances_synced wallet=%s snapshots=%s",
            wallet.pk,
            created_for_wallet,
        )

    return summary


def reconcile_ledger_balances(
    *,
    repair: bool = True,
    max_accounts: int | None = None,
    start_after: str = "",
) -> dict:
    """Recompute cached balances from posted lines and repair drift.

    ``max_accounts`` bounds one pass so a large book cannot monopolise a worker;
    ``start_after`` lets the scheduled task rotate through the rest in later
    runs. The default remains an unbounded full pass for operator use.
    """

    checked = 0
    repaired = 0
    drift = []
    unresolved = []
    truncated = False
    last_code = start_after

    queryset = Account.objects.all().order_by("code")
    if start_after:
        queryset = queryset.filter(code__gt=start_after)
    if max_accounts is not None:
        queryset = queryset[: max(int(max_accounts), 0)]
        truncated = True

    for reference in queryset.iterator():
        with transaction.atomic():
            account = Account.objects.select_for_update().get(pk=reference.pk)
            total = ZERO
            for amount in account.lines.filter(entry__status=EntryStatus.POSTED).values_list(
                "amount", flat=True
            ).iterator():
                total += _decimal(amount)
            expected = _quantize(-total if account.normal_balance == NormalBalance.CREDIT else total)
            cached = _quantize(_decimal(account.balance_cached))
            checked += 1
            last_code = account.code
            if expected == cached:
                continue

            entry = {
                "account": account.code,
                "asset": account.asset.slug if account.asset_id else None,
                "cached": str(cached),
                "expected": str(expected),
                "drift": str(expected - cached),
            }
            if repair and not (account.enforce_non_negative and expected < ZERO):
                account.balance_cached = expected
                account.balance_updated_at = timezone.now()
                account.save(update_fields=["balance_cached", "balance_updated_at", "updated_at"])
                repaired += 1
                drift.append(entry)
            else:
                unresolved.append(entry)

    return {
        "accounts_checked": checked,
        "accounts_repaired": repaired,
        "drift": drift,
        "unresolved": unresolved,
        "last_account_code": last_code,
        "bounded": truncated,
    }


def _latest_snapshots(snapshot_at=None):
    exact_at = _parse_datetime(snapshot_at)
    if exact_at is not None:
        return {
            (row.wallet_id, row.asset_id): row
            for row in WalletBalanceSnapshot.objects.filter(snapshot_at=exact_at)
        }

    latest = {}
    snapshots = (
        WalletBalanceSnapshot.objects.select_related("asset")
        .order_by("wallet_id", "asset_id", "-snapshot_at")
        .iterator()
    )
    for snapshot in snapshots:
        key = (snapshot.wallet_id, snapshot.asset_id)
        latest.setdefault(key, snapshot)
    return latest


def infer_swept_deposits(*, snapshot_at=None) -> dict:
    """Mark whole credited deposits swept after a configured auto-sweep.

    Inference is deliberately narrow: the wallet must have a provider sweep task,
    a treasury wallet must be configured as withdrawal source, and the provider
    balance must have fallen by at least the whole deposit amounts. Partial falls
    are reported as unresolved rather than guessed.
    """

    exact_snapshot_at = _parse_datetime(snapshot_at)
    taken_at = exact_snapshot_at or timezone.now()
    if not str(effective_fystack_config().get("TREASURY_WALLET_ID") or "").strip():
        return {
            "skipped": "treasury_wallet_not_configured",
            "marked_swept": 0,
            "deposit_ids": [],
            "unresolved": [],
        }

    snapshots = _latest_snapshots(exact_snapshot_at)
    marked_ids: list[str] = []
    unresolved = []

    wallets = CustodyWallet.objects.filter(
        purpose=WalletPurpose.USER,
        status=WalletStatus.ACTIVE,
        fystack_wallet_id__isnull=False,
        sweep_task_id__isnull=False,
        owner_user__isnull=False,
    )
    for wallet in wallets.iterator():
        deposits = (
            Deposit.objects.filter(
                wallet=wallet,
                status=DepositStatus.CREDITED,
                swept_at__isnull=True,
                is_sandbox=False,
            )
            .select_related("asset")
            .order_by("credited_at", "created_at")
        )
        deposits_by_asset: dict[object, list[Deposit]] = defaultdict(list)
        for deposit in deposits:
            deposits_by_asset[deposit.asset_id].append(deposit)

        for asset_id, asset_deposits in deposits_by_asset.items():
            snapshot = snapshots.get((wallet.pk, asset_id))
            if snapshot is None:
                unresolved.append(
                    {
                        "wallet_id": str(wallet.pk),
                        "asset": asset_deposits[0].asset.slug,
                        "reason": "missing_balance_snapshot",
                    }
                )
                continue

            unswept_total = _quantize(sum((_decimal(item.amount) for item in asset_deposits), ZERO))
            provider_balance = _quantize(_decimal(snapshot.confirmed_balance))
            if provider_balance >= unswept_total:
                continue

            tolerance = _decimal(asset_deposits[0].asset.smallest_unit)
            remaining_shortfall = unswept_total - provider_balance
            for deposit in asset_deposits:
                amount = _quantize(_decimal(deposit.amount))
                if amount > remaining_shortfall + tolerance:
                    break
                with transaction.atomic():
                    locked = Deposit.objects.select_for_update().get(pk=deposit.pk)
                    if locked.swept_at is not None:
                        continue
                    note = (
                        "Marked swept by custody reconciliation: provider user-wallet balance fell "
                        "by this credited amount while the configured Fystack sweep task is active."
                    )
                    locked.swept_at = taken_at
                    locked.notes = ((locked.notes or "") + "\n" + note).strip()[:4000]
                    locked.save(update_fields=["swept_at", "notes", "updated_at"])
                    marked_ids.append(str(locked.pk))
                    remaining_shortfall -= amount

            if remaining_shortfall > tolerance:
                unresolved.append(
                    {
                        "wallet_id": str(wallet.pk),
                        "asset": asset_deposits[0].asset.slug,
                        "provider_balance": str(provider_balance),
                        "unswept_total": str(unswept_total),
                        "unresolved_shortfall": str(_quantize(remaining_shortfall)),
                    }
                )

    return {
        "marked_swept": len(marked_ids),
        "deposit_ids": marked_ids,
        "unresolved": unresolved,
    }


def reconcile_custody_balances(*, snapshot_at=None) -> dict:
    """Compare provider balances with the matching ledger scope.

    Treasury wallets are compared against the treasury asset account. Customer
    wallets are compared against the sum of customer liability accounts, because
    unswept customer funds are still in the customer's custody wallet and must
    not be counted as treasury. Comparing everything against treasury would
    report a discrepancy for every unswept deposit.
    """

    snapshots = _latest_snapshots(snapshot_at)
    if not snapshots:
        return {
            "skipped": "no_balance_snapshots",
            "treasury": [],
            "users": [],
            "discrepancies": [],
        }

    treasury_provider: dict[object, Decimal] = defaultdict(lambda: ZERO)
    user_provider: dict[object, Decimal] = defaultdict(lambda: ZERO)
    wallets = _wallet_cache()
    for (wallet_id, asset_id), snapshot in snapshots.items():
        wallet = wallets.get(wallet_id)
        if wallet is None:
            continue
        target = user_provider if wallet.owner_user_id else treasury_provider
        target[asset_id] += _decimal(snapshot.confirmed_balance)

    treasury_accounts = {
        account.asset_id: account
        for account in Account.objects.filter(code__startswith="platform:treasury:")
        if account.asset_id
    }
    user_accounts: dict[object, Decimal] = defaultdict(lambda: ZERO)
    for account in Account.objects.filter(
        account_type="liability", owner_user__isnull=False
    ).only("asset_id", "balance_cached"):
        if account.asset_id:
            user_accounts[account.asset_id] += _decimal(account.balance_cached)

    asset_ids = (
        set(treasury_provider)
        | set(user_provider)
        | set(treasury_accounts)
        | {key for key, value in user_accounts.items() if value}
    )
    assets = {asset.pk: asset for asset in Asset.objects.filter(pk__in=asset_ids)}

    treasury_rows = []
    user_rows = []
    discrepancies = []
    for asset_id, asset in sorted(assets.items(), key=lambda item: item[1].slug):
        tolerance = _decimal(asset.smallest_unit)

        treasury = treasury_accounts.get(asset_id)
        treasury_expected = _quantize(_decimal(treasury.balance_cached)) if treasury else ZERO
        treasury_confirmed = _quantize(treasury_provider.get(asset_id, ZERO))
        treasury_difference = _quantize(treasury_confirmed - treasury_expected)
        treasury_row = {
            "asset": asset.slug,
            "provider_confirmed": str(treasury_confirmed),
            "ledger_treasury": str(treasury_expected),
            "difference": str(treasury_difference),
        }
        treasury_rows.append(treasury_row)

        users_expected = _quantize(user_accounts.get(asset_id, ZERO))
        users_confirmed = _quantize(user_provider.get(asset_id, ZERO))
        users_difference = _quantize(users_confirmed - users_expected)
        user_row = {
            "asset": asset.slug,
            "provider_confirmed": str(users_confirmed),
            "ledger_customer_liabilities": str(users_expected),
            "difference": str(users_difference),
        }
        user_rows.append(user_row)

        for scope, row, difference in (
            ("treasury", treasury_row, treasury_difference),
            ("users", user_row, users_difference),
        ):
            if abs(difference) > tolerance:
                discrepancies.append({"scope": scope, **row})
                logger.warning(
                    "custody_balance_discrepancy scope=%s asset=%s provider=%s ledger=%s difference=%s",
                    scope,
                    asset.slug,
                    row["provider_confirmed"],
                    row.get("ledger_treasury", row.get("ledger_customer_liabilities")),
                    difference,
                )

    unswept = (
        Deposit.objects.filter(status=DepositStatus.CREDITED, swept_at__isnull=True, is_sandbox=False)
        .values("asset__slug")
        .order_by("asset__slug")
    )
    unswept_counts: dict[str, int] = defaultdict(int)
    for row in unswept:
        unswept_counts[row["asset__slug"]] += 1

    return {
        "treasury": treasury_rows,
        "users": user_rows,
        "discrepancies": discrepancies,
        "unswept_credited_counts": dict(unswept_counts),
    }


def _wallet_cache() -> dict:
    """Wallet id -> row for the current snapshot pass (small, per-run cache)."""
    return {wallet.pk: wallet for wallet in CustodyWallet.objects.only("id", "owner_user_id", "purpose")}


def poll_pending_deposits(*, limit: int = 100) -> dict:
    """Recover deposits whose confirmation/webhook processing was interrupted."""

    summary = {
        "examined": 0,
        "promoted": 0,
        "credited": 0,
        "ignored": 0,
        "skipped_review": 0,
    }
    deposits = (
        Deposit.objects.filter(
            status__in=(DepositStatus.DETECTED, DepositStatus.PENDING, DepositStatus.CONFIRMED),
            ledger_entry__isnull=True,
            is_sandbox=False,
        )
        .select_related("asset", "user", "wallet")
        .order_by("first_seen_at", "created_at")[: max(limit, 0)]
    )

    for reference in deposits:
        summary["examined"] += 1
        with transaction.atomic():
            deposit = Deposit.objects.select_for_update().select_related("asset", "user", "wallet").get(pk=reference.pk)
            if deposit.requires_review:
                summary["skipped_review"] += 1
                continue

            required = deposit.confirmations_required or deposit.asset.confirmations_required
            if deposit.status in (DepositStatus.DETECTED, DepositStatus.PENDING) and deposit.confirmations >= required:
                deposit.status = DepositStatus.CONFIRMED
                deposit.confirmations = required
                deposit.confirmed_at = deposit.confirmed_at or timezone.now()
                deposit.save(update_fields=["status", "confirmations", "confirmed_at", "updated_at"])
                summary["promoted"] += 1

            if deposit.status != DepositStatus.CONFIRMED:
                continue
            if _decimal(deposit.amount) < _decimal(deposit.asset.min_deposit_credit):
                deposit.status = DepositStatus.IGNORED
                deposit.notes = (
                    f"Below minimum credit amount {deposit.asset.min_deposit_credit} {deposit.asset.symbol}."
                )[:2000]
                deposit.save(update_fields=["status", "notes", "updated_at"])
                summary["ignored"] += 1
                continue

            entry = credit_deposit(deposit)
            if entry is not None:
                summary["credited"] += 1

    return summary


RECONCILE_BATCH_SIZE = 5_000
LEDGER_RECONCILE_CURSOR = "ledger:reconcile:cursor"


def run_reconciliation(client=None) -> dict:
    """Run ledger repair, provider sync, sweep inference and custody variance checks."""

    from django.core.cache import cache

    cursor = cache.get(LEDGER_RECONCILE_CURSOR, "")
    ledger = reconcile_ledger_balances(
        repair=True, max_accounts=RECONCILE_BATCH_SIZE, start_after=cursor
    )
    if ledger["bounded"] and ledger["accounts_checked"] >= RECONCILE_BATCH_SIZE and ledger["last_account_code"]:
        cache.set(LEDGER_RECONCILE_CURSOR, ledger["last_account_code"], timeout=None)
    else:
        # The pass reached the end of the book; the next run starts from the top.
        cache.delete(LEDGER_RECONCILE_CURSOR)
    try:
        sync = sync_wallet_balances(client=client)
    except FystackNotConfigured:
        return {
            "ledger": ledger,
            "sync": {"skipped": "fystack_not_configured", "errors": []},
            "sweeps": {"skipped": "fystack_not_configured", "marked_swept": 0, "deposit_ids": [], "unresolved": []},
            "custody": {"skipped": "fystack_not_configured", "assets": [], "discrepancies": []},
        }

    sweeps = infer_swept_deposits(snapshot_at=sync["snapshot_at"])
    custody = reconcile_custody_balances(snapshot_at=sync["snapshot_at"])
    return {"ledger": ledger, "sync": sync, "sweeps": sweeps, "custody": custody}
