"""Double-entry ledger.

Design rules, in the order they matter:

1. **Balances are derived, never authoritative.** `Account.balance_cached` is a
   denormalised performance field. The truth is `SUM(EntryLine.amount)` for that
   account and asset. A reconciliation job recomputes it and alerts on any
   drift. If the cached value and the sum ever disagree, the sum wins.

2. **Every movement is a balanced journal entry.** For each asset in an entry,
   the signed line amounts sum to exactly zero. Deposits, withdrawals, rental
   fees, hardware upgrades, mining accruals, refunds and manual adjustments all
   go through the same path. There is no "just set the balance" code anywhere.

3. **Sign convention.** Positive = debit, negative = credit. User custodial
   balances are LIABILITY accounts with a credit normal balance, because funds
   we hold for a customer are money we owe them. Platform revenue is INCOME.
   Getting this backwards is the single most common cause of a negative-balance
   bug that turns into a solvency problem.

4. **Idempotency is mandatory.** Every entry carries an `idempotency_key`.
   Fystack redelivers webhooks and Celery retries tasks, so without a unique key
   a single deposit can be credited twice. The key is unique at the database
   level, not just checked in application code, because a race between two
   workers will beat an application-level check.

5. **Entries are immutable once posted.** Corrections are made by posting a new
   reversing entry, never by editing or deleting. Under MiCA and AMLR the
   operator must be able to reproduce the books as they stood on any given date.

Account codes are human-readable natural keys (`user:<uuid>:BTC`,
`platform:treasury:BTC`, `revenue:mining-fee:EUR`) so that a trial balance can
be read without joining six tables.
"""
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.common.exceptions import LedgerImbalanceError
from apps.common.fields import ZERO, CryptoAmountField, FiatAmountField
from apps.common.models import BaseModel, UUIDPrimaryKey

# NUMERIC(38,18) rounds at the 18th decimal. Balances that could round must be
# quantised explicitly before storage so the rounding is a decision, not luck.
QUANT = Decimal("0." + "0" * 18)

# Bounded retries for the optimistic-lock update in JournalEntry.post(): a
# concurrent posting to the same account is a race to re-read, not a failure
# that should abort the caller's transaction.
_OPTIMISTIC_LOCK_RETRIES = 3


class AccountType(models.TextChoices):
    ASSET = "asset", "Asset"
    LIABILITY = "liability", "Liability"
    EQUITY = "equity", "Equity"
    INCOME = "income", "Income"
    EXPENSE = "expense", "Expense"


class OwnerType(models.TextChoices):
    USER = "user", "Customer"
    TREASURY = "treasury", "Platform treasury / hot wallet"
    COLD_STORAGE = "cold_storage", "Platform cold storage"
    REVENUE = "revenue", "Platform revenue"
    COST = "cost", "Platform cost (electricity, pool fees)"
    ESCROW = "escrow", "In-flight / settlement"
    SYSTEM = "system", "System suspense"


class NormalBalance(models.TextChoices):
    DEBIT = "debit", "Debit"
    CREDIT = "credit", "Credit"


class AccountStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    FROZEN = "frozen", "Frozen - no postings permitted"
    CLOSED = "closed", "Closed"


class Account(BaseModel):
    """A ledger account, optionally scoped to one user and one asset."""

    code = models.CharField(max_length=190, unique=True, db_index=True, help_text="Natural key, e.g. user:<uuid>:BTC")
    name = models.CharField(max_length=190)
    account_type = models.CharField(max_length=12, choices=AccountType.choices, db_index=True)
    owner_type = models.CharField(max_length=16, choices=OwnerType.choices, default=OwnerType.SYSTEM)
    normal_balance = models.CharField(max_length=6, choices=NormalBalance.choices, default=NormalBalance.DEBIT)

    owner_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ledger_accounts",
        help_text="Set for customer accounts only.",
    )
    asset = models.ForeignKey(
        "pricing.Asset",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ledger_accounts",
        help_text="Null only for fiat-denominated reporting accounts.",
    )

    status = models.CharField(max_length=8, choices=AccountStatus.choices, default=AccountStatus.ACTIVE)

    balance_cached = CryptoAmountField(
        default=ZERO,
        help_text="Signed in the account's normal-balance direction. Derived from EntryLine totals.",
    )
    balance_updated_at = models.DateTimeField(null=True, blank=True)

    # A customer's custodial balance must never go negative. Revenue and
    # suspense accounts may legitimately pass through zero.
    enforce_non_negative = models.BooleanField(default=False)
    allow_posting = models.BooleanField(default=True)

    is_system = models.BooleanField(default=False, help_text="Created by bootstrap, not deletable.")
    version = models.PositiveBigIntegerField(default=0, help_text="Optimistic lock for balance updates.")
    opened_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["owner_user", "asset", "account_type"],
                name="uniq_user_asset_account_type",
                condition=models.Q(owner_user__isnull=False, asset__isnull=False),
            ),
            models.CheckConstraint(
                condition=models.Q(balance_cached__gte=0) | models.Q(enforce_non_negative=False),
                name="non_negative_balance_when_enforced",
            ),
        ]
        indexes = [
            models.Index(fields=["owner_user", "asset"], name="account_owner_asset_idx"),
            models.Index(fields=["account_type", "owner_type"], name="account_type_owner_idx"),
        ]
        ordering = ("code",)

    def __str__(self) -> str:
        return f"{self.code} [{self.balance_cached}]"

    @property
    def available_balance(self) -> Decimal:
        return self.balance_cached

    def refresh_balance(self) -> Decimal:
        """Recompute `balance_cached` from the posted lines. The source of truth."""
        total = (
            self.lines.filter(entry__status=EntryStatus.POSTED)
            .aggregate(total=models.Sum("amount"))
            .get("total")
        ) or ZERO
        signed = Decimal(total)
        if self.normal_balance == NormalBalance.CREDIT:
            signed = -signed
        self.balance_cached = signed.quantize(QUANT)
        self.balance_updated_at = timezone.now()
        return self.balance_cached


class EntryStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    POSTED = "posted", "Posted"
    REVERSED = "reversed", "Reversed"
    FAILED = "failed", "Failed"


class EntryType(models.TextChoices):
    # Custody in / out
    DEPOSIT = "deposit", "Customer deposit credited"
    WITHDRAWAL = "withdrawal", "Customer withdrawal"
    WITHDRAWAL_FEE = "withdrawal_fee", "Network fee on withdrawal"
    WITHDRAWAL_RETURN = "withdrawal_return", "Failed withdrawal returned to balance"
    # Commerce
    RENTAL_FEE = "rental_fee", "Miner rental payment"
    HARDWARE_PURCHASE = "hardware_purchase", "Miner upgrade purchase"
    RENEWAL = "renewal", "Rental renewal"
    REFUND = "refund", "Refund"
    # Mining economics
    MINING_REWARD = "mining_reward", "Reward distributed from the fleet"
    POOL_PAYOUT = "pool_payout", "Pool payout received by the platform"
    ELECTRICITY_COST = "electricity_cost", "Electricity cost allocation"
    PLATFORM_FEE = "platform_fee", "Platform fee income"
    # Housekeeping
    GAS_FEE = "gas_fee", "Network gas consumed"
    SWEEP = "sweep", "Internal treasury consolidation"
    ADJUSTMENT = "adjustment", "Manual correction - requires dual authorisation"
    OPENING_BALANCE = "opening_balance", "Account opened"
    SANDBOX_GRANT = "sandbox_grant", "Explore-mode demo funds - never real"


class JournalEntry(BaseModel):
    """One balanced accounting event."""

    entry_type = models.CharField(max_length=24, choices=EntryType.choices, db_index=True)
    status = models.CharField(max_length=8, choices=EntryStatus.choices, default=EntryStatus.DRAFT, db_index=True)

    description = models.CharField(max_length=255, blank=True, default="")

    # Unique so a redelivered Fystack webhook or a retried Celery task cannot
    # credit the same deposit twice. Enforced in the database.
    idempotency_key = models.CharField(max_length=190, unique=True, db_index=True)

    # Generic link back to the originating domain object. A CharField pair is
    # used instead of a GenericForeignKey so it stays queryable and indexable
    # without the contenttypes join.
    reference_model = models.CharField(max_length=64, blank=True, default="", db_index=True)
    reference_id = models.UUIDField(null=True, blank=True, db_index=True)

    # Accrual epoch this entry belongs to, when it came from reward distribution.
    epoch_start = models.DateTimeField(null=True, blank=True)
    epoch_end = models.DateTimeField(null=True, blank=True)

    eur_value = FiatAmountField(
        default=ZERO,
        help_text="Valuation at posting time, for MiCA/AMLR threshold reporting.",
    )
    fx_rate = FiatAmountField(default=ZERO, help_text="Rate used for eur_value, per unit of the primary asset.")
    fx_currency = models.CharField(max_length=3, default="EUR")

    posted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="posted_entries", help_text="Null for system-generated entries.",
    )
    reversal_of = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversals"
    )
    reversed_by_entry = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_entries"
    )

    request_id = models.CharField(max_length=64, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status="draft") | models.Q(posted_at__isnull=False),
                name="posted_entry_has_timestamp",
            ),
        ]
        indexes = [
            models.Index(fields=["entry_type", "-posted_at"], name="entry_type_posted_idx"),
            models.Index(fields=["reference_model", "reference_id"], name="entry_reference_idx"),
            models.Index(fields=["status", "-created_at"], name="entry_status_created_idx"),
        ]
        ordering = ("-created_at",)
        verbose_name_plural = "Journal entries"

    def __str__(self) -> str:
        return f"{self.entry_type} {self.status} {self.idempotency_key}"

    def clean(self):
        super().clean()
        if self.reversal_of_id and self.reversal_of_id == self.pk:
            raise ValidationError("An entry cannot reverse itself.")

    def imbalance_by_asset(self) -> dict:
        """Return {asset_id: net} for any asset whose lines do not sum to zero.

        The sum is taken in Python over Decimal values rather than with a
        database SUM: SQLite stores NUMERIC as a float, so an aggregate of
        exact-looking amounts such as 0.0102 - 0.01 - 0.0002 can come back as
        5e-19 and falsely fail the balance check. Python Decimal arithmetic is
        exact on every backend.
        """
        totals: dict = {}
        for asset_id, amount in self.lines.values_list("asset_id", "amount"):
            key = asset_id or "__fiat__"
            totals[key] = totals.get(key, ZERO) + (amount or ZERO)
        return {key: total for key, total in totals.items() if total != ZERO}

    def assert_balanced(self) -> None:
        """Raise unless every asset in this entry nets to exactly zero."""
        if not self.lines.exists():
            raise LedgerImbalanceError("A journal entry must have at least one line.", details={"entry": str(self.pk)})
        imbalance = self.imbalance_by_asset()
        if imbalance:
            raise LedgerImbalanceError(
                "Journal entry does not balance per asset.",
                details={"entry": str(self.pk), "imbalance": {str(k): str(v) for k, v in imbalance.items()}},
            )

    @transaction.atomic
    def post(self, *, posted_by=None, eur_value: Decimal | None = None) -> "JournalEntry":
        """Validate, freeze and apply the entry to cached account balances.

        Must be called inside the caller's transaction so that a failure to
        update any account balance rolls the whole entry back.
        """
        if self.status == EntryStatus.POSTED:
            return self
        if self.status == EntryStatus.REVERSED:
            raise LedgerImbalanceError("A reversed entry cannot be posted again.")

        self.assert_balanced()

        self.status = EntryStatus.POSTED
        self.posted_at = timezone.now()
        self.posted_by = posted_by
        if eur_value is not None:
            self.eur_value = eur_value
        self.save()

        for line in self.lines.select_related("account").iterator():
            account = line.account
            # Bounded optimistic-lock retry: another worker may post to this
            # account between our read and our update. Re-read the fresh row
            # and recompute instead of aborting the whole transaction, which
            # would turn a harmless race into a failed deposit or order
            # payment needing an operator replay. Business failures
            # (frozen/overdrafted accounts) still raise immediately.
            for _attempt in range(_OPTIMISTIC_LOCK_RETRIES):
                if not account.allow_posting:
                    raise LedgerImbalanceError(
                        f"Account {account.code} does not accept postings.",
                        details={"account": account.code},
                    )
                if account.status != AccountStatus.ACTIVE:
                    raise LedgerImbalanceError(
                        f"Account {account.code} is {account.status}.",
                        details={"account": account.code},
                    )

                # Line amounts are debit-positive. The cached balance is held in the
                # account's normal direction, so a credit (negative amount) on a
                # credit-normal liability account increases the balance a customer
                # sees. Getting this backwards is how user balances go negative.
                if account.normal_balance == NormalBalance.DEBIT:
                    delta = Decimal(line.amount)
                else:
                    delta = -Decimal(line.amount)

                new_balance = (Decimal(account.balance_cached) + delta).quantize(QUANT)

                if account.enforce_non_negative and new_balance < ZERO:
                    from apps.common.exceptions import InsufficientBalanceError

                    raise InsufficientBalanceError(
                        f"Posting would drive {account.code} to {new_balance}.",
                        details={"account": account.code, "resulting_balance": str(new_balance)},
                    )

                # `version` in the filter makes this an optimistic lock: if another
                # worker posted to the same account concurrently, zero rows update
                # and we re-read the fresh balance and retry.
                updated = Account.objects.filter(pk=account.pk, version=account.version).update(
                    balance_cached=new_balance,
                    balance_updated_at=timezone.now(),
                    version=models.F("version") + 1,
                )
                if updated:
                    break
                fresh = Account.objects.filter(pk=account.pk).first()
                if fresh is None:
                    raise LedgerImbalanceError(
                        f"Account {account.code} disappeared mid-posting.",
                        details={"account": account.code},
                    )
                account = fresh
            else:
                raise LedgerImbalanceError(
                    f"Concurrent modification on account {account.code}; the transaction was aborted.",
                    details={"account": account.code},
                )

            line.running_balance_after = new_balance.quantize(QUANT)
            line.save(update_fields=["running_balance_after"])

        return self

    @transaction.atomic
    def reverse(self, *, reason: str, posted_by=None) -> "JournalEntry":
        """Post a mirroring entry. The original is never modified."""
        if self.status != EntryStatus.POSTED:
            raise LedgerImbalanceError("Only posted entries can be reversed.")
        if self.reversed_by_entry_id:
            raise LedgerImbalanceError("This entry has already been reversed.")

        mirror = JournalEntry.objects.create(
            entry_type=self.entry_type,
            status=EntryStatus.DRAFT,
            description=f"Reversal: {reason}"[:255],
            idempotency_key=f"reversal:{self.pk}",
            reference_model=self.reference_model,
            reference_id=self.reference_id,
            epoch_start=self.epoch_start,
            epoch_end=self.epoch_end,
            eur_value=self.eur_value,
            fx_rate=self.fx_rate,
            fx_currency=self.fx_currency,
            reversal_of=self,
            metadata={"reversal_reason": reason},
        )
        for line in self.lines.all():
            EntryLine.objects.create(
                entry=mirror,
                account=line.account,
                asset=line.asset,
                amount=(-Decimal(line.amount)).quantize(QUANT),
                memo=f"reversal of line {line.pk}",
                sequence=line.sequence,
            )
        mirror.post(posted_by=posted_by)

        self.status = EntryStatus.REVERSED
        self.reversed_by_entry = mirror
        self.save(update_fields=["status", "reversed_by_entry", "updated_at"])
        return mirror


class EntryLine(UUIDPrimaryKey):
    """One leg of a journal entry. Positive = debit, negative = credit."""

    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines")
    asset = models.ForeignKey(
        "pricing.Asset", null=True, blank=True, on_delete=models.PROTECT, related_name="entry_lines"
    )
    amount = CryptoAmountField(
        default=ZERO,
        help_text="Signed. Positive debits the account, negative credits it.",
    )
    sequence = models.PositiveSmallIntegerField(default=0)
    memo = models.CharField(max_length=255, blank=True, default="")
    running_balance_after = CryptoAmountField(
        null=True, blank=True,
        help_text="Account balance immediately after this line posted. Audit convenience.",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~models.Q(amount=ZERO), name="entry_line_amount_nonzero"),
            models.UniqueConstraint(fields=["entry", "sequence"], name="uniq_entry_line_sequence"),
        ]
        indexes = [
            models.Index(fields=["account", "-entry"], name="entryline_account_idx"),
            models.Index(fields=["asset"], name="entryline_asset_idx"),
        ]
        ordering = ("entry", "sequence")

    def __str__(self) -> str:
        return f"{self.account.code} {self.amount}"

    @property
    def direction(self) -> str:
        return "debit" if self.amount >= 0 else "credit"


class TrialBalance(UUIDPrimaryKey):
    """Point-in-time proof that the books balance.

    Generated per accounting day. If `is_balanced` is False, the platform has an
    accounting defect and reward distribution must be halted until it is fixed.
    """

    as_of = models.DateField(unique=True, db_index=True)
    total_debits = CryptoAmountField(default=ZERO)
    total_credits = CryptoAmountField(default=ZERO)
    asset_breakdown = models.JSONField(default=dict, blank=True, help_text="{asset_id: {debits, credits, net}}")
    accounts_count = models.PositiveIntegerField(default=0)
    entries_count = models.PositiveIntegerField(default=0)
    is_balanced = models.BooleanField(default=False)
    computed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("-as_of",)


class ReconciliationStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    MATCHED = "matched", "Matched"
    DISCREPANCY = "discrepancy", "Discrepancy found"
    RESOLVED = "resolved", "Resolved"
    ESCALATED = "escalated", "Escalated"


class ReconciliationRun(BaseModel):
    """Ledger vs. custody-provider balance comparison.

    The internal ledger says what we believe we owe customers; Fystack says what
    is actually on chain. These must agree. A persistent gap means either a
    missed webhook, an uncredited deposit, or a withdrawal that left the wallet
    without being journalled - all of which are solvency-relevant.
    """

    scope = models.CharField(max_length=32, default="wallet_balances", db_index=True)
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=ReconciliationStatus.choices, default=ReconciliationStatus.PENDING)

    ledger_total = models.JSONField(default=dict, blank=True, help_text="{asset: amount} per the internal ledger.")
    custody_total = models.JSONField(default=dict, blank=True, help_text="{asset: amount} reported by Fystack.")
    deltas = models.JSONField(default=dict, blank=True, help_text="{asset: ledger - custody}.")

    items_checked = models.PositiveIntegerField(default=0)
    discrepancies_found = models.PositiveIntegerField(default=0)
    auto_corrected = models.PositiveIntegerField(default=0)

    run_at = models.DateTimeField(default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="recon_runs"
    )
    notes = models.TextField(blank=True, default="")

    class Meta:
        indexes = [models.Index(fields=["status", "-run_at"], name="recon_status_run_idx")]
        ordering = ("-run_at",)

    def __str__(self) -> str:
        return f"{self.scope} {self.run_at:%Y-%m-%d %H:%M} - {self.status}"
