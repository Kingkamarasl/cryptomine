"""The self-operated mining fleet.

This app is what makes the platform's yields defensible. Because the operator
owns the hardware, every unit of hashrate sold to a customer must be traceable
to a rig in a facility, and every reward distributed must be traceable to a
pool payout actually received.

Three models carry that traceability:

* `FleetCapacitySnapshot` records total, sold and unsold hashrate over time.
  `MINING.MAX_CAPACITY_UTILISATION` is enforced against it: the platform refuses
  to sell hashrate it does not have. Overselling is how a legitimate fleet
  operator quietly becomes a Ponzi - the shortfall has to be funded from
  somewhere, and it is always funded from new deposits.

* `PoolPayout` is the real money in. Reward distribution is bounded by the sum
  of payouts for the epoch, never by a target rate.

* `RigTelemetry` is the evidence. When a customer disputes a low reward, the
  answer is the rig's actual hashrate and uptime for that epoch, not an
  assertion.

Electricity and pool fees are modelled as costs deducted before distribution,
because netting them after the fact is how a fleet ends up distributing rewards
it did not earn.
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from apps.common.fields import (
    ZERO,
    CryptoAmountField,
    EfficiencyField,
    EncryptedCharField,
    FiatAmountField,
    HashrateField,
    PowerField,
    UnsignedCryptoAmountField,
)
from apps.common.models import BaseModel
from apps.common.validators import validate_iso_country


class FacilityStatus(models.TextChoices):
    OPERATIONAL = "operational", "Operational"
    COMMISSIONING = "commissioning", "Commissioning"
    MAINTENANCE = "maintenance", "Under maintenance"
    OFFLINE = "offline", "Offline"
    DECOMMISSIONED = "decommissioned", "Decommissioned"


class Facility(BaseModel):
    """A physical site hosting rigs."""

    name = models.CharField(max_length=128, unique=True)
    code = models.CharField(max_length=16, unique=True, help_text="Short site code, e.g. REY-01.")
    country = models.CharField(max_length=2, validators=[validate_iso_country])
    region = models.CharField(max_length=90, blank=True, default="")
    address_line = models.CharField(max_length=255, blank=True, default="")

    capacity_kw = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    contracted_kw = models.DecimalField(max_digits=12, decimal_places=2, default=0, help_text="Power actually contracted.")
    cooling_type = models.CharField(
        max_length=32, blank=True, default="air", help_text="air, immersion, hydro."
    )
    pue = models.DecimalField(
        max_digits=5, decimal_places=3, default=1.4,
        help_text="Power usage effectiveness. Total draw / IT draw. Drives the real electricity cost.",
    )

    status = models.CharField(max_length=16, choices=FacilityStatus.choices, default=FacilityStatus.COMMISSIONING)
    operational_since = models.DateField(null=True, blank=True)
    operator = models.CharField(max_length=128, blank=True, default="", help_text="Third-party hosting provider, if any.")
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ("code",)
        verbose_name_plural = "Facilities"

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class RigStatus(models.TextChoices):
    ONLINE = "online", "Online and mining"
    OFFLINE = "offline", "Offline"
    DEGRADED = "degraded", "Online but underperforming"
    MAINTENANCE = "maintenance", "Under maintenance"
    RETIRED = "retired", "Retired"


class MiningRig(BaseModel):
    """One physical mining machine."""

    facility = models.ForeignKey(Facility, on_delete=models.PROTECT, related_name="rigs")
    name = models.CharField(max_length=128)
    serial_number = models.CharField(max_length=128, unique=True)
    make = models.CharField(max_length=64, blank=True, default="", help_text="e.g. Bitmain, MicroBT, Whatsminer.")
    model = models.CharField(max_length=64, blank=True, default="", help_text="e.g. Antminer S21, M60S.")
    algorithm = models.CharField(
        max_length=32, db_index=True,
        help_text="sha256, scrypt, kHeavyHash, ethash-legacy, etc. Determines the coin and the difficulty series.",
    )

    nominal_hashrate_ths = HashrateField(help_text="Rated hashrate in TH/s.")
    measured_hashrate_ths = HashrateField(default=ZERO, help_text="Denormalised latest telemetry value.")
    power_draw_w = PowerField(help_text="Rated power draw in watts at nominal hashrate.")
    efficiency_jth = EfficiencyField(help_text="Joules per terahash. Lower is better.")

    status = models.CharField(max_length=16, choices=RigStatus.choices, default=RigStatus.OFFLINE, db_index=True)
    management_ip = models.GenericIPAddressField(null=True, blank=True)
    firmware_version = models.CharField(max_length=64, blank=True, default="")

    deployed_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    purchased_at = models.DateField(null=True, blank=True)
    purchase_cost = FiatAmountField(default=ZERO, help_text="For depreciation and unit-economics reporting.")
    purchase_currency = models.CharField(max_length=3, default="EUR")

    # Capacity control. A rig marked unsellable still contributes to fleet
    # telemetry but cannot back a new customer contract - used for rigs reserved
    # as spares or running down before retirement.
    is_sellable = models.BooleanField(default=True)
    sellable_hashrate_ths = HashrateField(
        default=ZERO,
        help_text="Portion of measured hashrate available to sell. Kept below nominal to leave failure headroom.",
    )

    # --- Operating controls (simulated fleet physics) ------------------------
    # Operating profile mirrors the Antminer simulator: eco/normal/turbo scale
    # hashrate, power and heat together so upgrades and derating are honest.
    operating_mode = models.CharField(
        max_length=16,
        choices=(
            ("eco", "Eco - reduced hashrate and power"),
            ("normal", "Normal - nameplate operation"),
            ("turbo", "Turbo - increased hashrate at higher heat"),
        ),
        default="normal",
        db_index=True,
        help_text="Mining profile. eco/normal/turbo scale hashrate, power and heat.",
    )
    # Fan control: auto follows a temperature curve, manual pins a fixed speed,
    # max runs fans at 100% regardless of temperature.
    fan_mode = models.CharField(
        max_length=16,
        choices=(
            ("auto", "Automatic fan curve"),
            ("manual", "Manual fixed fan speed"),
            ("max", "Maximum cooling"),
        ),
        default="auto",
        db_index=True,
        help_text="Fan control mode.",
    )
    manual_fan_pct = models.PositiveSmallIntegerField(
        default=75,
        validators=[MinValueValidator(20), MaxValueValidator(100)],
        help_text="Manual fan target percentage when fan_mode is manual.",
    )
    # Thermal shutdown threshold, in Celsius. Above it the rig trips offline.
    temp_limit_c = models.PositiveSmallIntegerField(
        default=90,
        validators=[MinValueValidator(75), MaxValueValidator(105)],
        help_text="Thermal shutdown threshold in °C.",
    )
    # Fault state. A rig with an injected fault is treated as degraded/faulted
    # until a staff member acknowledges and clears it (and the rig has cooled).
    fault_state = models.CharField(
        max_length=32,
        default="none",
        db_index=True,
        help_text="Simulated fault state: none, thermal, performance, board.",
    )
    fault_board = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Index of the faulted hashboard (0-based), when fault_state is set.",
    )
    fault_details = models.TextField(blank=True, default="", help_text="Human-readable fault description.")
    fault_injected_at = models.DateTimeField(null=True, blank=True, help_text="When the fault was injected.")

    # Persisted simulation state between ticks. Keeps the physics continuous
    # (temperature, fan speed, hashrate, power, energy) without deriving it from
    # telemetry history on every tick. Written by apps.fleet.tasks.simulate_rig.
    sim_state = models.JSONField(
        default=dict,
        blank=True,
        help_text="Persistent rig simulation state (temperature, fan, hashrate, power, energy).",
    )

    # --- Real telemetry collection -------------------------------------------
    # Three sources can write RigTelemetry, in precedence order:
    #   1. rig_agent  - on-rig agent PUSHES signed samples to
    #      POST /fleet/rigs/<pk>/telemetry-ingest/ (HMAC with telemetry_secret)
    #   2. rig_http   - server POLLS collector_url for a JSON sample
    #   3. simulator  - physics model, only for rigs with no recent real sample
    collector_url = models.CharField(
        max_length=512,
        blank=True,
        default="",
        help_text="HTTP(S) JSON telemetry endpoint polled by poll_rig_collectors. Blank disables polling.",
    )
    telemetry_secret = EncryptedCharField(
        blank=True,
        default="",
        help_text="HMAC-SHA256 shared secret for signed push ingestion from the on-rig agent. Encrypted at rest.",
    )
    last_collector_at = models.DateTimeField(null=True, blank=True, help_text="Last successful/attempted collection.")
    last_collector_status = models.CharField(
        max_length=16, blank=True, default="", help_text="Last collection outcome: ok or error."
    )
    last_collector_error = models.TextField(blank=True, default="", help_text="Last collector error detail.")

    notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(nominal_hashrate_ths__gte=0), name="rig_nominal_hashrate_non_negative"
            ),
            models.CheckConstraint(condition=models.Q(power_draw_w__gte=0), name="rig_power_non_negative"),
        ]
        indexes = [
            models.Index(fields=["facility", "status"], name="rig_facility_status_idx"),
            models.Index(fields=["algorithm", "status"], name="rig_algo_status_idx"),
        ]
        ordering = ("facility", "name")

    def __str__(self) -> str:
        return f"{self.name} ({self.model}) [{self.status}]"

    @property
    def daily_energy_kwh(self) -> float:
        """Energy drawn per day at rated power, in kWh."""
        return float(self.power_draw_w) * 24 / 1000


class MiningPool(BaseModel):
    """A pool the fleet mines against."""

    name = models.CharField(max_length=128, unique=True)
    algorithm = models.CharField(max_length=32, db_index=True)
    stratum_host = models.CharField(max_length=255)
    stratum_port = models.PositiveIntegerField(default=3333)
    payout_asset = models.ForeignKey(
        "pricing.Asset", on_delete=models.PROTECT, related_name="pools",
        help_text="Asset the pool settles in. Must match the algorithm's coin.",
    )
    payout_address = models.CharField(max_length=190, blank=True, default="")

    fee_bps = models.PositiveIntegerField(default=200, help_text="Pool fee in basis points. 200 == 2%.")
    payout_threshold = UnsignedCryptoAmountField(default=ZERO)
    payout_schedule = models.CharField(max_length=32, blank=True, default="daily")
    api_base_url = models.CharField(max_length=255, blank=True, default="", help_text="For stats ingestion.")
    api_key_encrypted = models.CharField(max_length=512, blank=True, default="")

    # --- Payout ingestion ------------------------------------------------------
    # How PoolPayout rows arrive. `manual` = staff enter them; `generic_api` =
    # poll api_base_url for a JSON payout list (Bearer api_key_encrypted);
    # `mempool_btc` = watch payout_address on-chain via mempool.space;
    # `webhook` = pool/worker system POSTs signed events to
    # POST /fleet/pools/<pk>/payout-webhook/ (HMAC-SHA256 with webhook_secret).
    ingest_provider = models.CharField(
        max_length=16,
        choices=(
            ("manual", "Manual entry"),
            ("generic_api", "Poll pool API (generic JSON)"),
            ("mempool_btc", "Watch payout address (mempool.space)"),
            ("webhook", "Signed webhook push"),
        ),
        default="manual",
        db_index=True,
        help_text="How PoolPayout rows are ingested for this pool.",
    )
    webhook_secret = EncryptedCharField(
        blank=True,
        default="",
        help_text="HMAC-SHA256 shared secret for the payout webhook. Encrypted at rest.",
    )
    last_ingest_at = models.DateTimeField(null=True, blank=True)
    last_ingest_status = models.CharField(max_length=16, blank=True, default="", help_text="ok or error.")
    last_ingest_error = models.TextField(blank=True, default="")

    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ("name",)

    def __str__(self) -> str:
        return f"{self.name} ({self.algorithm})"


class RigAssignment(BaseModel):
    """Which pool a rig mines against, over time.

    Historical rather than current-state-only, so that rewards for a past epoch
    can be attributed to the pool the rig was actually pointed at.
    """

    rig = models.ForeignKey(MiningRig, on_delete=models.PROTECT, related_name="assignments")
    pool = models.ForeignKey(MiningPool, on_delete=models.PROTECT, related_name="assignments")
    worker_name = models.CharField(max_length=128, blank=True, default="")
    assigned_at = models.DateTimeField(default=timezone.now)
    released_at = models.DateTimeField(null=True, blank=True)
    is_current = models.BooleanField(default=True, db_index=True)
    notes = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rig"], name="uniq_current_assignment_per_rig", condition=models.Q(is_current=True)
            ),
            models.CheckConstraint(
                condition=models.Q(released_at__isnull=True) | models.Q(is_current=False),
                name="released_assignment_not_current",
            ),
        ]
        ordering = ("-assigned_at",)

    def __str__(self) -> str:
        return f"{self.rig_id} -> {self.pool_id} @ {self.assigned_at:%Y-%m-%d}"


class RigTelemetry(BaseModel):
    """Time series of rig performance. Append-only.

    Sampled every few minutes. This is the evidence base for both reward
    distribution and customer disputes about uptime.
    """

    rig = models.ForeignKey(MiningRig, on_delete=models.CASCADE, related_name="telemetry")
    recorded_at = models.DateTimeField(default=timezone.now, db_index=True)

    hashrate_ths = HashrateField(default=ZERO)
    accepted_shares = models.PositiveBigIntegerField(default=0)
    rejected_shares = models.PositiveBigIntegerField(default=0)
    stale_shares = models.PositiveBigIntegerField(default=0)
    coin_mined = UnsignedCryptoAmountField(
        default=ZERO, help_text="Coin mined by this rig in this sample period."
    )

    temp_board_c = models.FloatField(null=True, blank=True)
    temp_chip_c = models.FloatField(null=True, blank=True)
    power_actual_w = PowerField(default=ZERO)
    fan_rpm = models.PositiveIntegerField(null=True, blank=True)
    uptime_seconds = models.PositiveBigIntegerField(default=0)
    is_mining = models.BooleanField(default=False)

    source = models.CharField(max_length=32, default="rig_api", help_text="rig_api, pool_api, manual.")
    raw_payload = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["rig", "recorded_at", "source"], name="uniq_telemetry_sample"),
        ]
        indexes = [models.Index(fields=["rig", "-recorded_at"], name="telemetry_rig_time_idx")]
        ordering = ("-recorded_at",)
        get_latest_by = "recorded_at"

    @property
    def rejection_rate(self) -> float:
        total = self.accepted_shares + self.rejected_shares + self.stale_shares
        return (self.rejected_shares + self.stale_shares) / total if total else 0.0


class PoolPayout(BaseModel):
    """Coins actually received from a pool. The real revenue behind rewards.

    Reward distribution for an epoch is bounded by the payouts recorded here. If
    the fleet underperforms, `accrual.ShortfallEvent` records the gap rather than
    silently paying users from somewhere else.
    """

    pool = models.ForeignKey(MiningPool, on_delete=models.PROTECT, related_name="payouts")
    asset = models.ForeignKey("pricing.Asset", on_delete=models.PROTECT, related_name="pool_payouts")
    facility = models.ForeignKey(
        Facility, null=True, blank=True, on_delete=models.SET_NULL, related_name="pool_payouts",
        help_text="Attributed site, when the pool account is per-facility.",
    )

    amount = UnsignedCryptoAmountField()
    tx_hash = models.CharField(max_length=190, blank=True, default="", db_index=True)
    received_at = models.DateTimeField(default=timezone.now, db_index=True)
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)

    eur_value = FiatAmountField(default=ZERO)
    eur_rate_used = FiatAmountField(default=ZERO)

    # Attribution of this payout to the rigs that earned it.
    hashrate_contributed_ths = HashrateField(default=ZERO)
    shares_accepted = models.PositiveBigIntegerField(default=0)

    received_into_wallet = models.ForeignKey(
        "wallets.CustodyWallet", null=True, blank=True, on_delete=models.SET_NULL, related_name="pool_payouts"
    )
    ledger_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="pool_payouts"
    )
    reconciled = models.BooleanField(default=False, help_text="Matched to a ledger entry and an on-chain tx.")
    raw_payload = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="pool_payout_positive")]
        indexes = [
            models.Index(fields=["asset", "-received_at"], name="payout_asset_time_idx"),
            models.Index(fields=["pool", "-received_at"], name="payout_pool_time_idx"),
        ]
        ordering = ("-received_at",)

    def __str__(self) -> str:
        return f"{self.amount} {self.asset_id} from {self.pool_id} @ {self.received_at:%Y-%m-%d}"


class ElectricityTariff(BaseModel):
    """Cost per kWh at a facility, over a period.

    Rates change. Reward netting must use the rate that applied during the
    epoch, not today's rate, or historical reward figures stop being
    reproducible.
    """

    facility = models.ForeignKey(Facility, on_delete=models.PROTECT, related_name="electricity_tariffs")
    currency = models.CharField(max_length=3, default="EUR")
    cost_per_kwh = models.DecimalField(max_digits=12, decimal_places=6)
    standing_charge_per_day = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    valid_from = models.DateField(db_index=True)
    valid_until = models.DateField(null=True, blank=True)
    includes_cooling = models.BooleanField(default=True, help_text="Whether PUE overhead is already priced in.")
    contract_reference = models.CharField(max_length=128, blank=True, default="")
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(cost_per_kwh__gte=0), name="tariff_cost_non_negative"),
            models.UniqueConstraint(
                fields=["facility", "valid_from"], name="uniq_tariff_facility_from"
            ),
        ]
        ordering = ("-valid_from",)

    def __str__(self) -> str:
        return f"{self.facility_id} {self.cost_per_kwh} {self.currency}/kWh from {self.valid_from}"


class MaintenanceWindow(BaseModel):
    """Planned or unplanned downtime for a rig or facility.

    Downtime reduces fleet output, and under pro-rata distribution it reduces
    every customer's reward for that epoch. Recording the cause lets the
    platform explain a low-earning day honestly instead of leaving users to
    assume they were shortchanged.
    """

    rig = models.ForeignKey(
        MiningRig, null=True, blank=True, on_delete=models.CASCADE, related_name="maintenance_windows"
    )
    facility = models.ForeignKey(
        Facility, null=True, blank=True, on_delete=models.CASCADE, related_name="maintenance_windows"
    )
    reason = models.CharField(max_length=255)
    category = models.CharField(
        max_length=32, default="planned",
        help_text="planned, hardware_failure, network_outage, power_outage, thermal, firmware.",
    )
    started_at = models.DateTimeField(db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    estimated_hashrate_loss_ths = HashrateField(default=ZERO)
    actual_hashrate_loss_ths = HashrateField(default=ZERO)
    customer_impacting = models.BooleanField(default=True, help_text="Whether it reduced distributed rewards.")
    resolved_by = models.CharField(max_length=128, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rig__isnull=False) | models.Q(facility__isnull=False),
                name="maintenance_scoped_to_rig_or_facility",
            ),
        ]
        ordering = ("-started_at",)

    def __str__(self) -> str:
        return f"{self.category}: {self.reason[:60]}"

    @property
    def duration_hours(self) -> float | None:
        if not self.ended_at:
            return None
        return (self.ended_at - self.started_at).total_seconds() / 3600


class NetworkDifficulty(BaseModel):
    """Network difficulty and block reward per algorithm, over time.

    The reward formula needs both. Difficulty is what makes a fixed hashrate
    produce a variable amount of coin, and it is the honest reason a customer's
    daily earnings move even when nothing about their miner changed.
    """

    algorithm = models.CharField(max_length=32, db_index=True)
    coin_symbol = models.CharField(max_length=16, db_index=True)
    difficulty = models.DecimalField(max_digits=38, decimal_places=4)
    block_reward = CryptoAmountField(default=ZERO)
    block_time_seconds = models.PositiveIntegerField(default=600)
    network_hashrate_ths = HashrateField(default=ZERO)
    captured_at = models.DateTimeField(default=timezone.now, db_index=True)
    source = models.CharField(max_length=64, default="mempool.space")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["algorithm", "captured_at", "source"], name="uniq_difficulty_sample"),
            models.CheckConstraint(condition=models.Q(difficulty__gt=0), name="difficulty_positive"),
        ]
        indexes = [models.Index(fields=["algorithm", "-captured_at"], name="difficulty_algo_time_idx")]
        ordering = ("-captured_at",)

    def __str__(self) -> str:
        return f"{self.coin_symbol} difficulty {self.difficulty} @ {self.captured_at:%Y-%m-%d}"


class FleetCapacitySnapshot(BaseModel):
    """Point-in-time view of how much hashrate exists and how much is sold.

    The oversell guard reads this. Selling more hashrate than the fleet can
    deliver is the exact mechanism by which a hardware-backed platform becomes
    an unfunded liability, so utilisation is measured continuously rather than
    checked at contract time alone.
    """

    algorithm = models.CharField(max_length=32, db_index=True)
    captured_at = models.DateTimeField(default=timezone.now, db_index=True)

    total_nominal_ths = HashrateField(default=ZERO, help_text="Sum of rated rig hashrate.")
    total_measured_ths = HashrateField(default=ZERO, help_text="Sum of telemetry hashrate - what the fleet is really doing.")
    sellable_ths = HashrateField(default=ZERO, help_text="Measured hashrate the platform is willing to contract.")
    sold_ths = HashrateField(default=ZERO, help_text="Hashrate under active customer contract.")
    unsold_ths = HashrateField(default=ZERO)

    rigs_total = models.PositiveIntegerField(default=0)
    rigs_online = models.PositiveIntegerField(default=0)
    rigs_degraded = models.PositiveIntegerField(default=0)
    rigs_offline = models.PositiveIntegerField(default=0)

    utilisation_pct = models.DecimalField(
        max_digits=6, decimal_places=3, default=0, help_text="sold / sellable * 100."
    )
    fleet_uptime_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    over_capacity_ceiling = models.BooleanField(
        default=False, help_text="True when utilisation exceeded MAX_CAPACITY_UTILISATION."
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["algorithm", "captured_at"], name="uniq_capacity_snapshot"),
        ]
        indexes = [models.Index(fields=["algorithm", "-captured_at"], name="capacity_algo_time_idx")]
        ordering = ("-captured_at",)

    def __str__(self) -> str:
        return f"{self.algorithm} {self.sold_ths}/{self.sellable_ths} TH/s @ {self.captured_at:%Y-%m-%d %H:%M}"
