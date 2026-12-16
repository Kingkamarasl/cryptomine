"""Custody integration with Fystack.

Fystack holds the keys; this app holds the *record* of what those keys control.
The internal ledger - not Fystack - is what the platform treats as the balance
of record, because a custody provider's view includes funds that have not yet
been credited to a customer and excludes liabilities it knows nothing about.

Model decisions worth knowing about:

* **One Hyper wallet per user.** `wallet_type="standard"` wallets are derived
  instantly from the workspace master seed, which is what makes per-user wallet
  generation cheap enough to do at registration. `wallet_purpose="user"` hides
  them from the Fystack dashboard so the operator's portal stays readable.
  Treasury and gas-tank wallets are separate rows with `owner_user=None`.

* **Deposit crediting is confirmation-gated and idempotent.** `Deposit.status`
  moves detected -> pending -> confirmed -> credited, and crediting posts a
  ledger entry keyed on `idempotency_key`. Fystack redelivers webhooks; without
  the key a retried callback would double-credit a customer.

* **Withdrawals are two-phase.** Request (hold funds in escrow via the ledger)
  then broadcast (sign through Fystack). If signing fails, the hold is reversed.
  A single-phase withdrawal that debits on request leaves the platform either
  short or exposed depending on which step failed.

* **Travel rule is captured before broadcast.** Under Regulation (EU)
  2023/1113 the CASP must hold originator and beneficiary data for the
  transfer. `TravelRuleRecord` is written while the withdrawal is still
  `pending_approval`, never retro-fitted afterwards.

* **Address-book changes carry a cooldown.** A newly added withdrawal address
  cannot be used until `cooldown_until` has passed. This is the single most
  effective control against account takeover draining a balance, and it costs
  one timestamp.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.common.fields import ZERO, FiatAmountField, UnsignedCryptoAmountField
from apps.common.models import BaseModel
from apps.common.validators import validate_address_for_chain


class WalletPurpose(models.TextChoices):
    USER = "user", "Customer deposit wallet"
    TREASURY = "treasury", "Platform treasury / hot wallet"
    COLD = "cold", "Cold storage"
    GAS_TANK = "gas_tank", "Gas sponsorship tank"
    REWARD = "reward", "Reward distribution wallet"


class WalletStatus(models.TextChoices):
    PENDING = "pending", "Creation in progress at Fystack"
    ACTIVE = "active", "Active"
    ERROR = "error", "Creation failed"
    ARCHIVED = "archived", "Archived"


class CustodyWallet(BaseModel):
    """A Fystack wallet, and which internal ledger accounts it maps to."""

    owner_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="custody_wallets", help_text="Null for platform-owned wallets.",
    )
    purpose = models.CharField(max_length=12, choices=WalletPurpose.choices, default=WalletPurpose.USER, db_index=True)
    label = models.CharField(max_length=128, blank=True, default="")

    fystack_wallet_id = models.UUIDField(null=True, blank=True, unique=True, db_index=True)
    fystack_wallet_type = models.CharField(
        max_length=16, default="standard",
        help_text="standard (Hyper), mpc, or hd_mpc. Hyper for per-user wallets.",
    )
    fystack_wallet_purpose = models.CharField(max_length=24, default="user")
    sweep_task_id = models.UUIDField(
        null=True, blank=True,
        help_text="Fystack sweep task consolidating this wallet into treasury.",
    )
    gas_sponsorship_enabled = models.BooleanField(default=False)

    status = models.CharField(max_length=10, choices=WalletStatus.choices, default=WalletStatus.PENDING, db_index=True)
    error_detail = models.TextField(blank=True, default="")
    raw_create_response = models.JSONField(default=dict, blank=True)

    creation_requested_at = models.DateTimeField(default=timezone.now)
    fystack_confirmed_at = models.DateTimeField(null=True, blank=True)
    last_balance_sync_at = models.DateTimeField(null=True, blank=True)

    deposits_enabled = models.BooleanField(default=True)
    withdrawals_enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["owner_user", "purpose"],
                name="uniq_wallet_per_user_purpose",
                condition=models.Q(owner_user__isnull=False),
            ),
        ]
        indexes = [models.Index(fields=["purpose", "status"], name="wallet_purpose_status_idx")]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        owner = self.owner_user_id or "platform"
        return f"{self.purpose}:{owner}:{self.fystack_wallet_id or 'pending'}"


class DepositAddress(BaseModel):
    """An on-chain address generated for a wallet + asset pair."""

    wallet = models.ForeignKey(CustodyWallet, on_delete=models.CASCADE, related_name="deposit_addresses")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="deposit_addresses")
    address = models.CharField(max_length=190, db_index=True)
    address_type = models.CharField(max_length=8, help_text="evm, sol, tron or btc - as Fystack expects.")
    qr_code_url = models.CharField(max_length=512, blank=True, default="", help_text="Returned by Fystack.")

    derivation_path = models.CharField(max_length=128, blank=True, default="")
    is_active = models.BooleanField(default=True)
    is_primary = models.BooleanField(default=False)
    first_used_at = models.DateTimeField(null=True, blank=True)
    total_deposits = models.PositiveIntegerField(default=0)
    total_received = UnsignedCryptoAmountField(default=ZERO)
    raw_response = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["address", "asset"], name="uniq_deposit_address_asset"),
            models.UniqueConstraint(
                fields=["wallet", "asset"],
                name="uniq_primary_address_per_wallet_asset",
                condition=models.Q(is_primary=True, is_active=True),
            ),
        ]
        indexes = [models.Index(fields=["wallet", "asset", "is_active"], name="depaddr_lookup_idx")]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.asset_id} {self.address}"


class DepositStatus(models.TextChoices):
    DETECTED = "detected", "Seen on chain, not yet confirmed"
    PENDING = "pending", "Awaiting confirmations"
    CONFIRMED = "confirmed", "Confirmations met, awaiting credit"
    CREDITED = "credited", "Credited to the customer ledger"
    IGNORED = "ignored", "Dust or unsupported - not credited"
    FAILED = "failed", "Could not be credited - investigate"
    RETURNED = "returned", "Refunded to sender"


class Deposit(BaseModel):
    """An inbound on-chain transfer to a customer's deposit address."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="deposits")
    wallet = models.ForeignKey(CustodyWallet, on_delete=models.PROTECT, related_name="deposits")
    address = models.ForeignKey(
        DepositAddress, null=True, blank=True, on_delete=models.SET_NULL, related_name="deposits"
    )
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="deposits")

    tx_hash = models.CharField(max_length=190, db_index=True)
    tx_index = models.PositiveSmallIntegerField(default=0, help_text="Output/vout index, for UTXO chains.")
    amount = UnsignedCryptoAmountField()
    confirmations = models.PositiveIntegerField(default=0)
    confirmations_required = models.PositiveSmallIntegerField(default=2)

    status = models.CharField(max_length=12, choices=DepositStatus.choices, default=DepositStatus.DETECTED, db_index=True)
    first_seen_at = models.DateTimeField(default=timezone.now, db_index=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    credited_at = models.DateTimeField(null=True, blank=True)

    eur_value_at_credit = FiatAmountField(default=ZERO, help_text="For AMLR threshold and monitoring.")
    ledger_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="deposits"
    )

    # Idempotency against webhook redelivery and polling overlap.
    idempotency_key = models.CharField(max_length=190, unique=True)
    fystack_event_id = models.CharField(max_length=190, blank=True, default="", db_index=True)
    detected_via = models.CharField(max_length=16, default="webhook", help_text="webhook or poll")

    swept_at = models.DateTimeField(null=True, blank=True, help_text="When Fystack moved it to treasury.")
    sweep_tx_hash = models.CharField(max_length=190, blank=True, default="")

    is_sandbox = models.BooleanField(
        default=False, help_text="Explore-mode demo deposit. Never real funds, never in the real ledger."
    )
    risk_flags = models.JSONField(default=list, blank=True, help_text="e.g. ['mixer_source', 'sanctioned_address']")
    requires_review = models.BooleanField(default=False)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="reviewed_deposits"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tx_hash", "tx_index", "asset"], name="uniq_deposit_txout"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="deposit_amount_positive"),
            models.CheckConstraint(
                condition=models.Q(status="credited") & models.Q(credited_at__isnull=False)
                | ~models.Q(status="credited"),
                name="credited_deposit_has_timestamp",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="deposit_user_idx"),
            models.Index(fields=["status", "-first_seen_at"], name="deposit_status_idx"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.amount} {self.asset_id} {self.tx_hash[:12]} [{self.status}]"

    @property
    def is_confirmations_met(self) -> bool:
        return self.confirmations >= self.confirmations_required

    @property
    def explorer_url(self) -> str:
        return self.asset.explorer_tx_url(self.tx_hash) if self.asset_id else ""


class WithdrawalStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PENDING_APPROVAL = "pending_approval", "Held for compliance approval"
    APPROVED = "approved", "Approved, awaiting signature"
    PROCESSING = "processing", "Signing / broadcasting"
    BROADCAST = "broadcast", "Broadcast, awaiting confirmation"
    CONFIRMED = "confirmed", "Confirmed on chain"
    REJECTED = "rejected", "Rejected"
    FAILED = "failed", "Failed at provider"
    REVERSED = "reversed", "Funds returned to balance"


class WithdrawalAddress(BaseModel):
    """Customer address book with an anti-takeover cooldown."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="withdrawal_addresses")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="withdrawal_addresses")
    address = models.CharField(max_length=190)
    label = models.CharField(max_length=64, blank=True, default="")

    is_whitelisted = models.BooleanField(default=False, help_text="Only whitelisted addresses may receive funds.")
    added_at = models.DateTimeField(default=timezone.now)
    cooldown_until = models.DateTimeField(
        null=True, blank=True,
        help_text="No withdrawals here until this passes. Defeats a stolen session draining the balance.",
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    ip_at_creation = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "asset", "address"], name="uniq_user_asset_address"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.label or self.address} ({self.asset_id})"

    @property
    def is_usable(self) -> bool:
        if not self.is_active or not self.is_whitelisted:
            return False
        return not (self.cooldown_until and self.cooldown_until > timezone.now())


class Withdrawal(BaseModel):
    """An outbound transfer to a customer-supplied address.

    Two-phase: funds are held in the ledger at request time, then released on
    successful broadcast. `total_debited` is amount + fee and is what the
    customer's balance actually drops by.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="withdrawals")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="withdrawals")
    address = models.ForeignKey(
        WithdrawalAddress, null=True, blank=True, on_delete=models.SET_NULL, related_name="withdrawals"
    )
    wallet = models.ForeignKey(
        CustodyWallet, null=True, blank=True, on_delete=models.PROTECT, related_name="withdrawals",
        help_text="Custody wallet the provider signs from: treasury when configured, else the user's Hyper wallet.",
    )

    destination_address = models.CharField(max_length=190)
    address_type = models.CharField(max_length=8)
    amount = UnsignedCryptoAmountField()
    network_fee = UnsignedCryptoAmountField(default=ZERO)
    platform_fee = UnsignedCryptoAmountField(default=ZERO)
    total_debited = UnsignedCryptoAmountField(default=ZERO)
    eur_value = FiatAmountField(default=ZERO)

    status = models.CharField(max_length=20, choices=WithdrawalStatus.choices, default=WithdrawalStatus.DRAFT, db_index=True)
    requested_at = models.DateTimeField(default=timezone.now, db_index=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_withdrawals",
        help_text="First approver. A different second approver is required before submission.",
    )
    second_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="second_approved_withdrawals",
        help_text="Second, distinct approver who authorised custody submission.",
    )
    second_approved_at = models.DateTimeField(null=True, blank=True)
    broadcast_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=255, blank=True, default="")

    fystack_withdrawal_id = models.UUIDField(
        null=True, blank=True, db_index=True,
        help_text="The provider's withdrawal-request id, used to match status webhooks.",
    )
    fystack_transaction_id = models.UUIDField(
        null=True, blank=True, db_index=True,
        help_text="The provider's on-chain transaction id, set when the withdrawal executes.",
    )
    tx_hash = models.CharField(max_length=190, blank=True, default="", db_index=True)
    ledger_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="withdrawals",
        help_text="The request-time hold: customer debit, withdrawal-payable credit.",
    )
    settlement_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
        related_name="withdrawal_settlements",
        help_text="Posted when the transfer is broadcast: payable debit, treasury credit.",
    )
    reversal_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="withdrawal_reversals",
        help_text="The mirror of the original hold, posted if the transfer fails.",
    )
    idempotency_key = models.CharField(max_length=190, unique=True)

    # Compliance gating
    travel_rule_required = models.BooleanField(default=False)
    kyc_tier_at_request = models.PositiveSmallIntegerField(default=0)
    requires_manual_approval = models.BooleanField(default=False)
    risk_flags = models.JSONField(default=list, blank=True)
    risk_score = models.PositiveSmallIntegerField(default=0)

    mfa_verified_at = models.DateTimeField(null=True, blank=True)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="withdrawal_amount_positive"),
            models.CheckConstraint(
                condition=models.Q(total_debited__gte=models.F("amount")),
                name="withdrawal_total_covers_amount",
            ),
            models.CheckConstraint(
                condition=models.Q(travel_rule_required=False) | models.Q(eur_value__gte=0),
                name="travel_rule_has_valuation",
            ),
            models.CheckConstraint(
                condition=models.Q(second_approved_by__isnull=True)
                | ~models.Q(second_approved_by=models.F("approved_by")),
                name="withdrawal_second_approver_differs",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "-requested_at"], name="withdrawal_user_idx"),
            models.Index(fields=["status", "-requested_at"], name="withdrawal_status_idx"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.amount} {self.asset_id} -> {self.destination_address[:10]}... [{self.status}]"

    def clean(self):
        super().clean()
        validate_address_for_chain(self.address_type, self.destination_address)

    @property
    def explorer_url(self) -> str:
        return self.asset.explorer_tx_url(self.tx_hash) if self.tx_hash and self.asset_id else ""


class TravelRuleRecord(BaseModel):
    """Regulation (EU) 2023/1113 originator + beneficiary data.

    Written before broadcast for any transfer at or above the configured EUR
    threshold, and for any transfer to a VASP that requires it regardless of
    amount. Stored separately from `Withdrawal` because the retention duty for
    transfer data outlives the operational life of the withdrawal row.
    """

    withdrawal = models.OneToOneField(Withdrawal, on_delete=models.PROTECT, related_name="travel_rule")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="travel_rule_records")
    amount = UnsignedCryptoAmountField()
    eur_value = FiatAmountField(default=ZERO)

    # Originator (the customer)
    originator_name = models.CharField(max_length=190)
    originator_address = models.CharField(max_length=255, blank=True, default="", help_text="Residential address.")
    originator_country = models.CharField(max_length=2, blank=True, default="")
    originator_account = models.CharField(max_length=190, blank=True, default="", help_text="Internal account ref.")
    originator_id_type = models.CharField(max_length=32, blank=True, default="", help_text="passport, national_id, ...")
    originator_id_number = models.CharField(max_length=190, blank=True, default="", help_text="Encrypted at rest in production.")
    originator_dob = models.DateField(null=True, blank=True)

    # Beneficiary
    beneficiary_name = models.CharField(max_length=190)
    beneficiary_account = models.CharField(max_length=190, help_text="The destination on-chain address.")
    beneficiary_address = models.CharField(max_length=255, blank=True, default="")
    beneficiary_country = models.CharField(max_length=2, blank=True, default="")
    beneficiary_is_self_hosted = models.BooleanField(
        default=False, help_text="Unhosted wallet. Triggers additional verification under AMLR."
    )
    self_hosted_ownership_verified = models.BooleanField(default=False)

    # Counterparty CASP
    beneficiary_vasp_name = models.CharField(max_length=190, blank=True, default="")
    beneficiary_vasp_lei = models.CharField(max_length=32, blank=True, default="")
    beneficiary_vasp_jurisdiction = models.CharField(max_length=2, blank=True, default="")

    transfer_purpose = models.CharField(max_length=64, blank=True, default="")
    protocol = models.CharField(max_length=32, blank=True, default="", help_text="notabene, trisa, sygna, manual.")
    counterparty_message_id = models.CharField(max_length=190, blank=True, default="")
    transmission_status = models.CharField(
        max_length=16, default="pending",
        help_text="pending, sent, acknowledged, rejected, not_applicable.",
    )
    transmitted_at = models.DateTimeField(null=True, blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [models.Index(fields=["transmission_status", "-created_at"], name="travelrule_status_idx")]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"TravelRule {self.originator_name} -> {self.beneficiary_name} [{self.transmission_status}]"


class WebhookEventStatus(models.TextChoices):
    RECEIVED = "received", "Received"
    PROCESSING = "processing", "Processing"
    PROCESSED = "processed", "Processed"
    DUPLICATE = "duplicate", "Duplicate delivery ignored"
    FAILED = "failed", "Processing failed"
    IGNORED = "ignored", "Not relevant"


class WebhookEvent(BaseModel):
    """Raw inbound custody webhook.

    Every payload is persisted before it is acted on. When a deposit goes
    missing, the only way to find out whether Fystack told us about it is to
    have the raw event. Signature verification is recorded, not assumed.
    """

    provider = models.CharField(max_length=32, default="fystack", db_index=True)
    event_id = models.CharField(max_length=190, unique=True, db_index=True)
    event_type = models.CharField(max_length=90, db_index=True)
    payload = models.JSONField(default=dict)
    headers = models.JSONField(default=dict, blank=True, help_text="Redacted: no auth headers are stored.")

    signature_valid = models.BooleanField(default=False)
    signature_check_error = models.CharField(max_length=255, blank=True, default="")

    status = models.CharField(
        max_length=12, choices=WebhookEventStatus.choices, default=WebhookEventStatus.RECEIVED, db_index=True
    )
    received_at = models.DateTimeField(default=timezone.now, db_index=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=8)
    error_detail = models.TextField(blank=True, default="")
    related_object_model = models.CharField(max_length=64, blank=True, default="")
    related_object_id = models.UUIDField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "received_at"], name="webhook_status_idx"),
            models.Index(fields=["event_type", "-received_at"], name="webhook_type_idx"),
        ]
        ordering = ("-received_at",)

    def __str__(self) -> str:
        return f"{self.event_type} {self.event_id[:12]} [{self.status}]"

    @property
    def retryable(self) -> bool:
        return self.status == WebhookEventStatus.FAILED and self.attempts < self.max_attempts


class CustodyApiCall(BaseModel):
    """Audit log of every call made to Fystack.

    Signing and transfer calls are the highest-risk operations the platform
    performs. Recording the endpoint, latency, response code and a redacted
    response body means an incident can be reconstructed without provider
    support. Request bodies are logged for reads but never for signing calls,
    which could carry material we do not want in a log store.
    """

    method = models.CharField(max_length=8)
    endpoint = models.CharField(max_length=255, db_index=True)
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    latency_ms = models.PositiveIntegerField(null=True, blank=True)
    succeeded = models.BooleanField(default=True)
    is_signing_call = models.BooleanField(default=False)
    error_detail = models.TextField(blank=True, default="")
    response_snippet = models.JSONField(default=dict, blank=True, help_text="Redacted.")
    request_id = models.CharField(max_length=64, blank=True, default="")
    wallet = models.ForeignKey(
        CustodyWallet, null=True, blank=True, on_delete=models.SET_NULL, related_name="api_calls"
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="custody_api_calls"
    )

    class Meta:
        indexes = [models.Index(fields=["-created_at", "succeeded"], name="custodycall_recent_idx")]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.method} {self.endpoint} -> {self.status_code}"


class WalletBalanceSnapshot(BaseModel):
    """Periodic custody-reported balance, for reconciliation against the ledger."""

    wallet = models.ForeignKey(CustodyWallet, on_delete=models.CASCADE, related_name="balance_snapshots")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="balance_snapshots")
    confirmed_balance = UnsignedCryptoAmountField(default=ZERO)
    unconfirmed_balance = UnsignedCryptoAmountField(default=ZERO)
    eur_value = FiatAmountField(default=ZERO)
    snapshot_at = models.DateTimeField(default=timezone.now, db_index=True)
    source = models.CharField(max_length=32, default="fystack_balances")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["wallet", "asset", "snapshot_at"], name="uniq_balance_snapshot"
            ),
        ]
        indexes = [models.Index(fields=["asset", "-snapshot_at"], name="balsnap_asset_idx")]
        ordering = ("-snapshot_at",)
