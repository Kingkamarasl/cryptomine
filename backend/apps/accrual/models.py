"""Reward distribution across an epoch.

This is the part of the platform that determines whether it is a real business
or a scheme, so the arithmetic is modelled explicitly rather than hidden in a
task.

**The epoch is the unit of distribution.** A fixed-length window (default 24h)
closes, and everything the fleet earned in that window is divided among the
miners that were active during it, weighted by contracted hashrate and time.

**Pro-rata on actual output.** For `reward_mode="pro_rata_actual"`:

    distributable = sum(pool payouts received in the epoch)
                    - electricity cost (metered kWh x facility tariff)
                    - platform fee (bps of gross)

    user_share    = (miner hashrate x seconds active) / sum(all miners, same)

    user_net      = distributable x user_share

No rate is promised. Earnings move with network difficulty, coin price, rig
uptime and pool luck - and each of those inputs is recorded on the epoch row, so
a customer asking why Tuesday paid less can be given the actual cause.

**The shortfall is recorded, never hidden.** `MINING.ENFORCE_NO_OVERSELL` makes
the distributor refuse to allocate more than `distributable`. If a SKU is set to
`fixed_rate` and the fleet cannot fund it, a `ShortfallEvent` is written with
the gap and the reason, and it must be explicitly resolved - either covered from
treasury by a human decision, or passed on to customers as a reduced payout.
Silently funding the gap from new deposits is the definition of the thing this
platform must not be, so the schema makes that path visible instead of easy.

**Projections are labelled as projections.** `RewardProjection` powers the
"estimated daily earnings" figure on the dashboard. It is derived from realised
epoch history, carries the epoch it was computed from, and is never a promise.
There is deliberately no field anywhere for a guaranteed yield.
"""
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.common.fields import (
    CRYPTO_DECIMAL_PLACES,
    ZERO,
    BasisPointField,
    FiatAmountField,
    HashrateField,
    UnsignedCryptoAmountField,
)
from apps.common.models import BaseModel

QUANT = Decimal("0." + "0" * CRYPTO_DECIMAL_PLACES)


class EpochStatus(models.TextChoices):
    OPEN = "open", "Open - accumulating"
    CLOSING = "closing", "Closing - inputs being gathered"
    CLOSED = "closed", "Closed - awaiting settlement"
    SETTLING = "settling", "Settlement in progress"
    SETTLED = "settled", "Settled - accruals posted"
    FAILED = "failed", "Failed - requires intervention"
    SHORTFALL = "shortfall", "Closed with an unfunded shortfall"


class AccrualEpoch(BaseModel):
    """One reward distribution window for one algorithm."""

    algorithm = models.CharField(max_length=32, db_index=True)
    reward_asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="accrual_epochs")

    period_start = models.DateTimeField(db_index=True)
    period_end = models.DateTimeField(db_index=True)
    duration_seconds = models.PositiveIntegerField(default=86400)
    status = models.CharField(max_length=12, choices=EpochStatus.choices, default=EpochStatus.OPEN, db_index=True)

    # --- Fleet inputs (what actually happened) -----------------------------
    fleet_hashrate_avg_ths = HashrateField(default=ZERO, help_text="Time-weighted average measured hashrate.")
    fleet_hashrate_nominal_ths = HashrateField(default=ZERO)
    fleet_uptime_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    rigs_online_avg = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    network_difficulty_avg = models.DecimalField(max_digits=38, decimal_places=4, default=0)
    energy_consumed_kwh = models.DecimalField(max_digits=16, decimal_places=3, default=0)

    # --- Real money in -----------------------------------------------------
    gross_pool_payout = UnsignedCryptoAmountField(
        default=ZERO, help_text="Sum of PoolPayout rows received in this window."
    )
    gross_pool_payout_eur = FiatAmountField(default=ZERO)
    rig_output_coin = UnsignedCryptoAmountField(
        default=ZERO, help_text="Sum of RigTelemetry.coin_mined in this window; rigs mine directly."
    )
    pool_fee_deducted = UnsignedCryptoAmountField(default=ZERO)
    payout_tx_count = models.PositiveIntegerField(default=0)

    # --- Costs -------------------------------------------------------------
    electricity_cost = FiatAmountField(default=ZERO)
    electricity_cost_currency = models.CharField(max_length=3, default="EUR")
    electricity_cost_in_asset = UnsignedCryptoAmountField(
        default=ZERO, help_text="Electricity cost converted at the epoch rate, deducted before distribution."
    )
    eur_rate_used = FiatAmountField(default=ZERO, help_text="Rate used for all EUR conversions in this epoch.")
    other_costs_eur = FiatAmountField(default=ZERO, help_text="Hosting, maintenance, bandwidth.")

    # --- What is actually available to distribute --------------------------
    platform_fee_bps = BasisPointField(default=0, help_text="Blended platform fee applied this epoch.")
    platform_fee_amount = UnsignedCryptoAmountField(default=ZERO)
    distributable_amount = UnsignedCryptoAmountField(
        default=ZERO,
        help_text="gross - pool fee - electricity - other costs - platform fee. This is the hard ceiling.",
    )
    reserved_amount = UnsignedCryptoAmountField(
        default=ZERO, help_text="Held back for rounding dust and dispute resolution."
    )

    # --- Customer-side aggregates ------------------------------------------
    sold_hashrate_avg_ths = HashrateField(default=ZERO, help_text="Time-weighted average contracted hashrate.")
    hashrate_seconds_total = models.DecimalField(
        max_digits=38, decimal_places=6, default=0,
        help_text="Sum over miners of (effective TH/s x seconds active). The pro-rata denominator.",
    )
    active_miner_count = models.PositiveIntegerField(default=0)
    accrual_count = models.PositiveIntegerField(default=0)

    # --- Distribution outcome ----------------------------------------------
    total_distributed = UnsignedCryptoAmountField(default=ZERO)
    total_electricity_deducted = UnsignedCryptoAmountField(default=ZERO)
    total_platform_fee_taken = UnsignedCryptoAmountField(default=ZERO)
    undistributed_residual = UnsignedCryptoAmountField(
        default=ZERO, help_text="distributable - distributed. Must be dust, not a real amount."
    )

    closed_at = models.DateTimeField(null=True, blank=True)
    settled_at = models.DateTimeField(null=True, blank=True)
    settled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="settled_epochs"
    )
    settlement_attempts = models.PositiveSmallIntegerField(default=0)
    error_detail = models.TextField(blank=True, default="")
    notes = models.TextField(blank=True, default="")
    inputs_snapshot = models.JSONField(
        default=dict, blank=True,
        help_text="Full input set at close time, so the epoch can be recomputed and audited later.",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["algorithm", "period_start"], name="uniq_epoch_algorithm_start"),
            models.CheckConstraint(
                condition=models.Q(period_end__gt=models.F("period_start")), name="epoch_end_after_start"
            ),
            models.CheckConstraint(
                condition=models.Q(distributable_amount__gte=0), name="epoch_distributable_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(total_distributed__lte=models.F("distributable_amount") + Decimal("0.000000000000000001")),
                name="epoch_never_over_distributes",
            ),
        ]
        indexes = [
            models.Index(fields=["algorithm", "-period_start"], name="epoch_algo_time_idx"),
            models.Index(fields=["status", "-period_end"], name="epoch_status_idx"),
        ]
        ordering = ("-period_start",)

    def __str__(self) -> str:
        return f"{self.algorithm} epoch {self.period_start:%Y-%m-%d %H:%M} [{self.status}]"

    @property
    def is_settled(self) -> bool:
        return self.status == EpochStatus.SETTLED

    @property
    def reward_per_ths_per_second(self) -> Decimal:
        """The epoch's unit rate. Useful for explaining a specific payout."""
        if not self.hashrate_seconds_total:
            return ZERO
        return (Decimal(self.distributable_amount) / Decimal(self.hashrate_seconds_total)).quantize(
            Decimal("0." + "0" * 24)
        )

    @property
    def eur_per_day_per_ths(self) -> Decimal:
        if not self.fleet_hashrate_avg_ths:
            return ZERO
        return (Decimal(self.gross_pool_payout_eur) / Decimal(self.fleet_hashrate_avg_ths)).quantize(
            Decimal("0.0001")
        )


class EpochRewardPool(BaseModel):
    """Per-asset view of what an epoch can pay out.

    Separate from `AccrualEpoch` because a pool payout can arrive in an asset
    other than the epoch's primary reward asset (some pools pay in a secondary
    coin), and those still need to be accounted for rather than dropped.
    """

    epoch = models.ForeignKey(AccrualEpoch, on_delete=models.CASCADE, related_name="reward_pools")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="epoch_pools")
    amount_available = UnsignedCryptoAmountField(default=ZERO)
    amount_distributed = UnsignedCryptoAmountField(default=ZERO)
    amount_reserved = UnsignedCryptoAmountField(default=ZERO)
    eur_value = FiatAmountField(default=ZERO)
    is_primary = models.BooleanField(default=True)
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["epoch", "asset"], name="uniq_epoch_asset_pool"),
            models.CheckConstraint(
                condition=models.Q(amount_distributed__lte=models.F("amount_available")),
                name="pool_never_over_distributes",
            ),
        ]
        ordering = ("epoch", "asset")

    def __str__(self) -> str:
        return f"epoch {self.epoch_id} {self.asset_id}: {self.amount_distributed}/{self.amount_available}"


class AccrualStatus(models.TextChoices):
    PENDING = "pending", "Computed, not posted"
    POSTED = "posted", "Posted to the ledger"
    VOID = "void", "Voided - epoch recomputed or disputed"
    WITHHELD = "withheld", "Withheld pending compliance review"
    DUST = "dust", "Below the minimum creditable amount"


class UserAccrual(BaseModel):
    """One customer's reward for one epoch.

    The row records every step of the arithmetic, not just the result. When a
    customer disputes a payout the answer is right here: their hashrate-seconds
    share, the gross, the electricity and fee deductions, and the net.
    """

    epoch = models.ForeignKey(AccrualEpoch, on_delete=models.PROTECT, related_name="accruals")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="accruals")
    miner = models.ForeignKey("miners.VirtualMiner", on_delete=models.PROTECT, related_name="accruals")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="accruals")
    reward_pool = models.ForeignKey(
        EpochRewardPool, null=True, blank=True, on_delete=models.PROTECT, related_name="accruals"
    )

    # --- Inputs ------------------------------------------------------------
    effective_hashrate_ths = HashrateField(default=ZERO, help_text="Averaged over the epoch.")
    active_seconds = models.PositiveIntegerField(default=0, help_text="Seconds the miner was actively mining.")
    hashrate_seconds = models.DecimalField(
        max_digits=38, decimal_places=6, default=0, help_text="effective_hashrate_ths x active_seconds."
    )
    hashrate_share = models.DecimalField(
        max_digits=20, decimal_places=16, default=0,
        help_text="This miner's fraction of the epoch total. Sums to 1.0 across all accruals.",
    )
    uptime_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0)

    # --- Arithmetic --------------------------------------------------------
    gross_amount = UnsignedCryptoAmountField(default=ZERO, help_text="distributable x hashrate_share.")
    electricity_deduction = UnsignedCryptoAmountField(default=ZERO)
    pool_fee_deduction = UnsignedCryptoAmountField(default=ZERO)
    platform_fee_deduction = UnsignedCryptoAmountField(default=ZERO)
    other_deduction = UnsignedCryptoAmountField(default=ZERO)
    net_amount = UnsignedCryptoAmountField(default=ZERO)

    eur_value = FiatAmountField(default=ZERO)
    eur_rate_used = FiatAmountField(default=ZERO)

    # --- Outcome -----------------------------------------------------------
    status = models.CharField(max_length=12, choices=AccrualStatus.choices, default=AccrualStatus.PENDING, db_index=True)
    ledger_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="accruals"
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=190, unique=True)

    withheld_reason = models.CharField(max_length=255, blank=True, default="")
    void_reason = models.CharField(max_length=255, blank=True, default="")
    rounding_residual = UnsignedCryptoAmountField(
        default=ZERO, help_text="Sub-dust remainder left unallocated by this accrual."
    )
    calculation_trace = models.JSONField(
        default=dict, blank=True,
        help_text="Every intermediate value used, so the number can be reproduced exactly.",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["epoch", "miner"], name="uniq_accrual_per_epoch_miner"),
            models.CheckConstraint(condition=models.Q(net_amount__gte=0), name="accrual_net_non_negative"),
            models.CheckConstraint(
                condition=models.Q(active_seconds__gte=0, active_seconds__lte=31_622_400),
                name="accrual_seconds_in_range",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="accrual_user_idx"),
            models.Index(fields=["epoch", "status"], name="accrual_epoch_status_idx"),
            models.Index(fields=["miner", "-created_at"], name="accrual_miner_idx"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.net_amount} {self.asset_id} epoch={self.epoch_id} [{self.status}]"

    @property
    def total_deductions(self) -> Decimal:
        return (
            Decimal(self.electricity_deduction)
            + Decimal(self.pool_fee_deduction)
            + Decimal(self.platform_fee_deduction)
            + Decimal(self.other_deduction)
        ).quantize(QUANT)


class ShortfallReason(models.TextChoices):
    FLEET_UNDERPERFORMANCE = "fleet_underperformance", "Fleet mined less than projected"
    DIFFICULTY_INCREASE = "difficulty_increase", "Network difficulty rose"
    PRICE_DROP = "price_drop", "Coin price fell, reducing fiat value of output"
    MAINTENANCE = "maintenance", "Planned or unplanned downtime"
    POOL_MISFORTUNE = "pool_misfortune", "Bad pool luck / low share of blocks found"
    OVERSOLD_CAPACITY = "oversold_capacity", "More hashrate sold than the fleet could deliver"
    ELECTRICITY_COST_SPIKE = "electricity_cost_spike", "Energy cost exceeded the modelled rate"
    OTHER = "other", "Other"


class ShortfallResolution(models.TextChoices):
    OPEN = "open", "Open"
    COVERED_FROM_TREASURY = "covered_from_treasury", "Covered from treasury"
    PASSED_TO_CUSTOMERS = "passed_to_customers", "Reduced payout, disclosed to customers"
    PARTIALLY_COVERED = "partially_covered", "Partially covered"
    WRITTEN_OFF = "written_off", "Written off"
    DISPUTED = "disputed", "Disputed"


class ShortfallEvent(BaseModel):
    """Recorded when the fleet could not fund what was owed.

    This row is the honesty mechanism. A shortfall is a real business event -
    rigs fail, difficulty rises, prices drop - and recording it with the cause
    and the resolution is what keeps the operator honest with both customers and
    regulators. Funding it silently from new deposits is the mechanism of a
    Ponzi; this model makes that impossible to do without an audit trail
    showing exactly that choice was made.
    """

    epoch = models.ForeignKey(AccrualEpoch, on_delete=models.PROTECT, related_name="shortfall_events")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="shortfall_events")

    expected_distributable = UnsignedCryptoAmountField(default=ZERO)
    actual_distributable = UnsignedCryptoAmountField(default=ZERO)
    shortfall_amount = UnsignedCryptoAmountField(default=ZERO)
    shortfall_eur = FiatAmountField(default=ZERO)
    shortfall_pct = models.DecimalField(max_digits=8, decimal_places=4, default=0)

    reason = models.CharField(max_length=32, choices=ShortfallReason.choices, default=ShortfallReason.OTHER)
    detail = models.TextField(blank=True, default="")
    affected_user_count = models.PositiveIntegerField(default=0)
    affected_miner_count = models.PositiveIntegerField(default=0)

    resolution = models.CharField(
        max_length=24, choices=ShortfallResolution.choices, default=ShortfallResolution.OPEN, db_index=True
    )
    covered_amount = UnsignedCryptoAmountField(default=ZERO)
    covered_from_account = models.ForeignKey(
        "ledger.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="shortfall_covers"
    )
    covered_ledger_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="shortfall_covers"
    )
    customer_disclosure_published = models.BooleanField(
        default=False, help_text="Whether affected customers were told, and how much they received less."
    )
    disclosure_text = models.TextField(blank=True, default="")

    detected_at = models.DateTimeField(default=timezone.now, db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="resolved_shortfalls"
    )
    escalated = models.BooleanField(default=False)
    notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(shortfall_amount__gte=0), name="shortfall_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(resolution="covered_from_treasury") & models.Q(covered_amount__gt=0)
                | ~models.Q(resolution="covered_from_treasury"),
                name="treasury_cover_has_amount",
            ),
        ]
        indexes = [models.Index(fields=["resolution", "-detected_at"], name="shortfall_open_idx")]
        ordering = ("-detected_at",)

    def __str__(self) -> str:
        return f"Shortfall {self.shortfall_amount} {self.asset_id} epoch={self.epoch_id} [{self.resolution}]"


class RewardProjection(BaseModel):
    """Estimated earnings, derived from realised history.

    Powers the "estimated daily earnings" figure in the UI. It is explicitly a
    projection over past epochs and is stored with the window it was computed
    from, so a stale projection can be detected rather than quietly presented as
    current. This is the only place in the schema where a forward-looking number
    exists, and it is never a contractual rate.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="reward_projections",
        help_text="Null for anonymous catalogue projections shown before purchase.",
    )
    sku = models.ForeignKey("miners.MinerSku", on_delete=models.CASCADE, related_name="reward_projections")
    miner = models.ForeignKey(
        "miners.VirtualMiner", null=True, blank=True, on_delete=models.CASCADE, related_name="reward_projections"
    )
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="reward_projections")

    hashrate_ths = HashrateField(default=ZERO, help_text="Hashrate the projection assumes.")
    based_on_epochs = models.PositiveSmallIntegerField(default=7, help_text="Rolling window length in epochs.")
    based_on_epoch = models.ForeignKey(
        AccrualEpoch, null=True, blank=True, on_delete=models.SET_NULL, related_name="projections"
    )
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)

    projected_daily_gross = UnsignedCryptoAmountField(default=ZERO)
    projected_daily_electricity = FiatAmountField(default=ZERO)
    projected_daily_platform_fee = UnsignedCryptoAmountField(default=ZERO)
    projected_daily_net = UnsignedCryptoAmountField(default=ZERO)
    projected_daily_net_eur = FiatAmountField(default=ZERO)

    # Variance is published alongside the estimate. Showing a mean with no
    # spread implies a stability that mining does not have.
    min_daily_net = UnsignedCryptoAmountField(default=ZERO, help_text="Worst epoch in the window.")
    max_daily_net = UnsignedCryptoAmountField(default=ZERO, help_text="Best epoch in the window.")
    stddev_daily_net = UnsignedCryptoAmountField(default=ZERO)
    confidence = models.CharField(
        max_length=8, default="low", choices=(("low", "Low"), ("medium", "Medium"), ("high", "High")),
        help_text="Low when the window is short or variance is high.",
    )

    computed_at = models.DateTimeField(default=timezone.now, db_index=True)
    is_stale = models.BooleanField(default=False)
    assumptions = models.JSONField(
        default=dict, blank=True,
        help_text="Difficulty, price, uptime and fee assumptions used. Published to the user.",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(min_daily_net__lte=models.F("max_daily_net")),
                name="projection_min_lte_max",
            ),
        ]
        indexes = [
            models.Index(fields=["sku", "-computed_at"], name="projection_sku_idx"),
            models.Index(fields=["user", "-computed_at"], name="projection_user_idx"),
        ]
        ordering = ("-computed_at",)

    def __str__(self) -> str:
        return f"Projection {self.sku_id} {self.projected_daily_net} {self.asset_id}/day @ {self.computed_at:%Y-%m-%d}"


class AccrualRun(BaseModel):
    """Execution log for one settlement pass.

    Settlement is retried on failure, so each attempt is recorded separately
    with its own outcome. Without this, a partially-settled epoch is very hard
    to diagnose: some customers got paid, some did not, and nothing says which.
    """

    epoch = models.ForeignKey(AccrualEpoch, on_delete=models.CASCADE, related_name="runs")
    attempt = models.PositiveSmallIntegerField(default=1)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=12,
        choices=(
            ("running", "Running"),
            ("succeeded", "Succeeded"),
            ("failed", "Failed"),
            ("partial", "Partial"),
        ),
        default="running",
        db_index=True,
    )
    accruals_created = models.PositiveIntegerField(default=0)
    accruals_posted = models.PositiveIntegerField(default=0)
    accruals_skipped = models.PositiveIntegerField(default=0)
    ledger_entries_posted = models.PositiveIntegerField(default=0)
    total_distributed = UnsignedCryptoAmountField(default=ZERO)
    residual_unallocated = UnsignedCryptoAmountField(default=ZERO)
    triggered_by = models.CharField(max_length=16, default="scheduler", help_text="scheduler, manual, retry.")
    triggered_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="accrual_runs"
    )
    celery_task_id = models.CharField(max_length=64, blank=True, default="")
    error_detail = models.TextField(blank=True, default="")
    metrics = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["epoch", "attempt"], name="uniq_accrual_run_attempt"),
        ]
        ordering = ("-started_at",)

    def __str__(self) -> str:
        return f"Run #{self.attempt} epoch={self.epoch_id} [{self.status}]"

    @property
    def duration_seconds(self) -> float | None:
        if not self.finished_at:
            return None
        return (self.finished_at - self.started_at).total_seconds()


class EarningsDailySummary(BaseModel):
    """Pre-aggregated daily earnings per user, for dashboard charts.

    Derived from `UserAccrual` and rebuildable from it at any time. It exists
    because a 12-month earnings chart queried by summing accrual rows on every
    dashboard load is slow enough that people start caching it ad hoc, and ad
    hoc caches drift from the ledger.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="earnings_daily")
    day = models.DateField(db_index=True)
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="earnings_daily")

    gross_amount = UnsignedCryptoAmountField(default=ZERO)
    electricity_cost_eur = FiatAmountField(default=ZERO)
    platform_fee = UnsignedCryptoAmountField(default=ZERO)
    net_amount = UnsignedCryptoAmountField(default=ZERO)
    net_eur_value = FiatAmountField(default=ZERO)

    active_miners = models.PositiveSmallIntegerField(default=0)
    total_hashrate_ths = HashrateField(default=ZERO)
    avg_uptime_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    epochs_settled = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "day", "asset"], name="uniq_earnings_daily"),
        ]
        indexes = [models.Index(fields=["user", "-day"], name="earnings_user_day_idx")]
        ordering = ("-day",)

    def __str__(self) -> str:
        return f"{self.user_id} {self.day} {self.net_amount} {self.asset_id}"
