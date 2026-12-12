"""Virtual miners sold to customers.

A `VirtualMiner` is a **contract on real fleet capacity**, not a simulation. It
entitles the holder to a slice of the hashrate the platform operates, and the
reward it produces is that slice of what the fleet actually mined.

The upgrade path (`HardwareModule` -> `VirtualMinerModule`) is modelled as a set
of components with explicit hashrate and efficiency contributions, plus
dependency and quantity limits. That matters for two reasons beyond product
design:

* **Capacity accounting.** `effective_hashrate_ths` is summed into
  `FleetCapacitySnapshot.sold_ths`. An upgrade that increases hashrate consumes
  fleet capacity, so the oversell guard has to see it. Treating upgrades as pure
  multipliers with no capacity cost is how a fleet quietly sells 150% of itself.
* **Power accounting.** Every module adds `power_draw_w_delta`, which feeds the
  electricity deduction. An upgrade that raises hashrate without raising energy
  cost would produce rewards the fleet never paid for.

`reward_mode` on the SKU decides how earnings are computed:

* `pro_rata_actual` (default, and the only defensible mode) - the user's share
  of the epoch's real distributable reward, weighted by contracted hashrate.
  Earnings vary with difficulty, uptime and coin price. Nothing is promised.
* `fixed_rate` - a declared daily amount. This creates an unconditional
  liability that the fleet may not cover, so it is gated behind
  `ACCRUAL_ENFORCE_NO_OVERSELL` and records a `ShortfallEvent` whenever the
  fleet cannot fund it. Exposed for treasury modelling, not recommended live.

Displayed "estimated APY" figures are always derived from realised history in
`accrual.RewardProjection` and are labelled as estimates. There is no field
anywhere in this schema for a guaranteed return, and that is intentional.
"""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from apps.common.fields import (
    CRYPTO_DECIMAL_PLACES,
    ZERO,
    BasisPointField,
    EfficiencyField,
    FiatAmountField,
    HashrateField,
    PowerField,
    UnsignedCryptoAmountField,
)
from apps.common.models import BaseModel

QUANT = Decimal("0." + "0" * CRYPTO_DECIMAL_PLACES)


class BillingPeriod(models.TextChoices):
    DAY = "day", "Daily"
    WEEK = "week", "Weekly"
    MONTH = "month", "Monthly (30-day term)"
    YEAR = "year", "Yearly (365-day term)"


class RewardMode(models.TextChoices):
    PRO_RATA_ACTUAL = "pro_rata_actual", "Pro-rata share of actual fleet rewards"
    FIXED_RATE = "fixed_rate", "Declared fixed rate (creates an unfunded liability risk)"


class ModuleType(models.TextChoices):
    GPU = "gpu", "GPU / hashboard"
    RAM = "ram", "Memory"
    PSU = "psu", "Power supply"
    COOLING = "cooling", "Cooling"
    STORAGE = "storage", "Storage"
    ASIC_BOARD = "asic_board", "ASIC control/hash board"
    FIRMWARE = "firmware", "Tuning firmware"
    NETWORK = "network", "Network optimisation"


class ModuleStatus(models.TextChoices):
    ACTIVE = "active", "On sale"
    HIDDEN = "hidden", "Hidden - existing owners keep theirs"
    RETIRED = "retired", "Retired"


class HardwareClass(models.TextChoices):
    """Physical mining device category the virtual contract is modelled on."""

    ASIC = "asic", "ASIC"
    GPU = "gpu", "GPU rig"
    CPU = "cpu", "CPU node"


class MinerSku(BaseModel):
    """A rentable virtual miner product."""

    name = models.CharField(max_length=128)
    slug = models.SlugField(max_length=128, unique=True)
    tier_name = models.CharField(max_length=32, blank=True, default="", help_text="e.g. Starter, Pro, Enterprise.")
    description = models.TextField(blank=True, default="")
    marketing_summary = models.CharField(max_length=255, blank=True, default="")
    image_url = models.CharField(max_length=512, blank=True, default="")

    hardware_class = models.CharField(
        max_length=8,
        choices=HardwareClass.choices,
        default=HardwareClass.ASIC,
        db_index=True,
        help_text="Device class the contract is modelled on: ASIC, GPU or CPU.",
    )
    reference_hardware = models.CharField(
        max_length=190,
        blank=True,
        default="",
        help_text="Real-world hardware this profile is comparable to, e.g. 'Bitmain Antminer S21'.",
    )

    algorithm = models.CharField(
        max_length=32, db_index=True,
        help_text="Must match a fleet algorithm, otherwise there is nothing to back it.",
    )
    reward_asset = models.ForeignKey(
        "pricing.Asset", on_delete=models.PROTECT, related_name="miner_skus",
        help_text="Asset rewards are distributed in.",
    )

    base_hashrate_ths = HashrateField(help_text="Contracted hashrate before any upgrades.")
    base_power_w = PowerField(help_text="Power draw at base hashrate.")
    base_efficiency_jth = EfficiencyField(default=ZERO)

    # --- Commercial terms --------------------------------------------------
    rental_asset = models.ForeignKey(
        "pricing.Asset", on_delete=models.PROTECT, related_name="rental_skus",
        help_text="Asset the rental fee is charged in.",
    )
    rental_price = UnsignedCryptoAmountField(help_text="Price per billing_period.")
    billing_period = models.CharField(max_length=8, choices=BillingPeriod.choices, default=BillingPeriod.MONTH)
    min_term_periods = models.PositiveSmallIntegerField(default=1)
    max_term_periods = models.PositiveSmallIntegerField(default=12)
    auto_renew_default = models.BooleanField(default=False)

    reward_mode = models.CharField(max_length=20, choices=RewardMode.choices, default=RewardMode.PRO_RATA_ACTUAL)
    # Only meaningful when reward_mode == fixed_rate. Creates a liability, so it
    # is deliberately separate from the pro-rata path and heavily constrained.
    fixed_daily_reward = UnsignedCryptoAmountField(
        default=ZERO, help_text="Per TH/s per day. Used only in fixed_rate mode."
    )

    platform_fee_bps = BasisPointField(default=1000, help_text="Platform cut of gross rewards. 1000 == 10%.")
    electricity_fee_bps = BasisPointField(default=0, help_text="Alternative to metered cost, when not metering.")
    meter_electricity = models.BooleanField(
        default=True, help_text="Deduct actual kWh cost rather than a flat bps fee."
    )
    pool_fee_passthrough = models.BooleanField(default=True, help_text="Pass the pool's fee through to the renter.")

    # --- Capacity control --------------------------------------------------
    total_supply = models.PositiveIntegerField(
        null=True, blank=True, help_text="Maximum concurrent instances. NULL means limited only by fleet capacity."
    )
    sold_count = models.PositiveIntegerField(default=0)
    sold_hashrate_ths = HashrateField(default=ZERO, help_text="Denormalised hashrate currently under contract.")

    # --- Eligibility -------------------------------------------------------
    requires_kyc_tier = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(0), MaxValueValidator(3)],
        help_text="Minimum tier to rent. Tier 0 (explore) can preview but not purchase.",
    )
    restricted_countries = models.JSONField(default=list, blank=True, help_text="ISO alpha-2 codes barred from this SKU.")
    is_featured = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, db_index=True)
    available_from = models.DateTimeField(null=True, blank=True)
    available_until = models.DateTimeField(null=True, blank=True)

    specs = models.JSONField(default=dict, blank=True, help_text="Free-form spec sheet for the product page.")
    sort_order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(base_hashrate_ths__gt=0), name="sku_hashrate_positive"),
            models.CheckConstraint(condition=models.Q(rental_price__gt=0), name="sku_price_positive"),
            models.CheckConstraint(
                condition=models.Q(min_term_periods__lte=models.F("max_term_periods")),
                name="sku_term_range_valid",
            ),
            models.CheckConstraint(
                condition=~models.Q(reward_mode="fixed_rate", fixed_daily_reward=0),
                name="fixed_rate_sku_needs_a_rate",
            ),
        ]
        indexes = [
            models.Index(fields=["is_active", "algorithm", "sort_order"], name="sku_catalog_idx"),
        ]
        ordering = ("sort_order", "rental_price")

    def __str__(self) -> str:
        return f"{self.name} ({self.base_hashrate_ths} TH/s)"

    @property
    def capacity_remaining(self) -> int | None:
        if self.total_supply is None:
            return None
        return max(self.total_supply - self.sold_count, 0)

    def price_for_term(self, periods: int) -> Decimal:
        """Total rental price for a term of `periods` billing periods."""
        return (Decimal(self.rental_price) * Decimal(periods)).quantize(QUANT)


class HardwareModule(BaseModel):
    """An upgradeable component that can be fitted to a virtual miner.

    Catalogue row. Each module states exactly what it adds - hashrate, power,
    efficiency - so a customer can see the trade-off rather than a vague
    "boost". A GPU that adds hashrate also adds power draw, and the electricity
    deduction rises accordingly; hiding that would make the upgrade look better
    than it is.
    """

    name = models.CharField(max_length=128)
    slug = models.SlugField(max_length=128, unique=True)
    module_type = models.CharField(max_length=16, choices=ModuleType.choices, db_index=True)
    tier_label = models.CharField(max_length=32, blank=True, default="", help_text="e.g. Mk I, Mk II, Pro.")
    description = models.TextField(blank=True, default="")
    image_url = models.CharField(max_length=512, blank=True, default="")

    # --- Effect ------------------------------------------------------------
    hashrate_bonus_ths = HashrateField(default=ZERO, help_text="Added hashrate. Consumes fleet capacity.")
    efficiency_multiplier = models.DecimalField(
        max_digits=6, decimal_places=4, default=1,
        help_text="Applied to the miner's J/TH. Below 1.0 is an improvement.",
    )
    power_draw_w_delta = PowerField(default=ZERO, help_text="Added power draw. Feeds the electricity deduction.")
    stability_bonus_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text="Reduces the miner's share of downtime losses.",
    )

    # --- Commercial terms --------------------------------------------------
    price_asset = models.ForeignKey(
        "pricing.Asset", on_delete=models.PROTECT, related_name="hardware_modules"
    )
    price = UnsignedCryptoAmountField()
    is_one_time_purchase = models.BooleanField(
        default=True, help_text="False means the module is rented alongside the miner term."
    )
    lifetime_of_parent = models.BooleanField(
        default=True, help_text="Module survives renewal and is lost only when the miner terminates."
    )

    # --- Constraints -------------------------------------------------------
    compatible_algorithms = models.JSONField(default=list, blank=True, help_text="Empty means all algorithms.")
    compatible_skus = models.ManyToManyField(MinerSku, blank=True, related_name="available_modules")
    requires_module = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="dependents",
        help_text="Prerequisite module. Enables a real upgrade tree rather than a flat shop.",
    )
    max_per_miner = models.PositiveSmallIntegerField(default=1)
    max_total_platform = models.PositiveIntegerField(
        null=True, blank=True, help_text="Global supply cap. NULL means unlimited."
    )
    units_sold = models.PositiveIntegerField(default=0)

    requires_kyc_tier = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=8, choices=ModuleStatus.choices, default=ModuleStatus.ACTIVE)
    sort_order = models.PositiveSmallIntegerField(default=100)
    specs = models.JSONField(default=dict, blank=True, help_text="e.g. {'ram_gb': 16, 'gpu_model': '...'}")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gt=0), name="module_price_positive"),
            models.CheckConstraint(condition=models.Q(max_per_miner__gte=1), name="module_max_at_least_one"),
        ]
        indexes = [models.Index(fields=["status", "module_type", "sort_order"], name="module_catalog_idx")]
        ordering = ("module_type", "sort_order", "price")

    def __str__(self) -> str:
        return f"{self.name} [{self.get_module_type_display()}]"

    def is_compatible_with(self, sku: "MinerSku") -> bool:
        if self.compatible_algorithms and sku.algorithm not in self.compatible_algorithms:
            return False
        linked = self.compatible_skus.exists()
        return (not linked) or self.compatible_skus.filter(pk=sku.pk).exists()


class VirtualMinerStatus(models.TextChoices):
    PROVISIONING = "provisioning", "Provisioning"
    ACTIVE = "active", "Mining"
    PAUSED = "paused", "Paused by user"
    SUSPENDED = "suspended", "Suspended by platform"
    EXPIRED = "expired", "Term expired"
    TERMINATED = "terminated", "Terminated"


class VirtualMiner(BaseModel):
    """A customer's rented miner instance.

    `effective_hashrate_ths` is the denormalised sum of the SKU base rate and
    every installed module. It is recomputed on any module change rather than
    summed on read, because the accrual worker reads it millions of times per
    epoch and a stale denormalisation is a far smaller risk than a wrong one.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="virtual_miners")
    sku = models.ForeignKey(MinerSku, on_delete=models.PROTECT, related_name="instances")
    order = models.ForeignKey(
        "orders.Order", null=True, blank=True, on_delete=models.SET_NULL, related_name="virtual_miners"
    )

    name = models.CharField(max_length=128, blank=True, default="", help_text="Customer-chosen label.")
    status = models.CharField(
        max_length=16, choices=VirtualMinerStatus.choices, default=VirtualMinerStatus.PROVISIONING, db_index=True
    )

    algorithm = models.CharField(max_length=32, db_index=True, help_text="Copied from the SKU at provision time.")
    reward_asset = models.ForeignKey(
        "pricing.Asset", on_delete=models.PROTECT, related_name="virtual_miners"
    )

    # --- Capacity ----------------------------------------------------------
    base_hashrate_ths = HashrateField()
    bonus_hashrate_ths = HashrateField(default=ZERO, help_text="Sum of installed modules.")
    effective_hashrate_ths = HashrateField(default=ZERO, help_text="base + bonus. This is what is sold from the fleet.")

    base_power_w = PowerField(default=ZERO)
    bonus_power_w = PowerField(default=ZERO)
    effective_power_w = PowerField(default=ZERO)
    effective_efficiency_jth = EfficiencyField(default=ZERO)

    # Backing. Which physical rigs this contract is allocated against. Kept as a
    # link so that a rig failure can be attributed to the customers it affected.
    allocated_rigs = models.ManyToManyField("fleet.MiningRig", blank=True, related_name="allocated_miners")
    allocation_note = models.CharField(max_length=255, blank=True, default="")

    # --- Term --------------------------------------------------------------
    term_periods = models.PositiveSmallIntegerField(default=1)
    billing_period = models.CharField(max_length=8, choices=BillingPeriod.choices, default=BillingPeriod.MONTH)
    auto_renew = models.BooleanField(default=False)
    provisioned_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    terminated_at = models.DateTimeField(null=True, blank=True)
    paused_at = models.DateTimeField(null=True, blank=True)
    total_paused_seconds = models.PositiveBigIntegerField(default=0, help_text="Pause does not extend the term.")

    # --- Lifetime performance (denormalised for the dashboard) -------------
    lifetime_gross_reward = UnsignedCryptoAmountField(default=ZERO)
    lifetime_electricity_cost = FiatAmountField(default=ZERO)
    lifetime_platform_fee = UnsignedCryptoAmountField(default=ZERO)
    lifetime_net_reward = UnsignedCryptoAmountField(default=ZERO)
    lifetime_epochs = models.PositiveIntegerField(default=0)
    uptime_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0)

    is_sandbox = models.BooleanField(
        default=False,
        help_text="Explore-mode demo miner. Runs on simulated numbers, earns nothing real.",
    )
    notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status="active") & models.Q(expires_at__isnull=False)
                | ~models.Q(status="active"),
                name="active_miner_has_expiry",
            ),
            models.CheckConstraint(
                condition=models.Q(effective_hashrate_ths__gte=0), name="miner_hashrate_non_negative"
            ),
        ]
        indexes = [
            models.Index(fields=["user", "status"], name="vminer_user_status_idx"),
            models.Index(fields=["status", "expires_at"], name="vminer_expiry_idx"),
            models.Index(fields=["algorithm", "status"], name="vminer_algo_idx"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.name or self.sku_id} - {self.effective_hashrate_ths} TH/s [{self.status}]"

    @property
    def is_earning(self) -> bool:
        return self.status == VirtualMinerStatus.ACTIVE and not self.is_sandbox

    @property
    def days_remaining(self) -> int | None:
        if not self.expires_at:
            return None
        delta = self.expires_at - timezone.now()
        return max(delta.days, 0)


class MinerRigAllocationStatus(models.TextChoices):
    RESERVED = "reserved", "Reserved for unpaid or paid order"
    ACTIVE = "active", "Backing an active customer contract"
    RELEASED = "released", "Capacity released"


class MinerRigAllocation(BaseModel):
    """Auditable, per-rig hashrate reserved for one unit of a rental order.

    A row is the authoritative capacity claim. The VirtualMiner.allocated_rigs
    M2M remains populated for compatibility, but is not used as the source of
    truth for new allocations.
    """

    order = models.ForeignKey(
        "orders.Order", null=True, blank=True, on_delete=models.PROTECT, related_name="rig_allocations",
        help_text="Source rental or upgrade order; null only for conservatively reconciled legacy backing.",
    )
    rig = models.ForeignKey(
        "fleet.MiningRig", on_delete=models.PROTECT, related_name="capacity_allocations"
    )
    miner = models.ForeignKey(
        VirtualMiner, null=True, blank=True, on_delete=models.SET_NULL, related_name="rig_allocations"
    )
    unit_index = models.PositiveIntegerField(
        help_text="Zero-based unit position within the rental order."
    )
    reserved_hashrate_ths = HashrateField(
        help_text="Exact portion of this rig's sellable hashrate committed to the unit."
    )
    status = models.CharField(
        max_length=12, choices=MinerRigAllocationStatus.choices,
        default=MinerRigAllocationStatus.RESERVED, db_index=True,
    )
    reserved_until = models.DateTimeField(db_index=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    release_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["order", "unit_index", "rig"], name="uniq_order_unit_rig_allocation"
            ),
            models.CheckConstraint(
                condition=models.Q(reserved_hashrate_ths__gt=0),
                name="rig_allocation_hashrate_positive",
            ),
        ]
        indexes = [
            models.Index(fields=["rig", "status"], name="rig_alloc_rig_status_idx"),
            models.Index(fields=["order", "status"], name="rig_alloc_order_status_idx"),
        ]
        ordering = ("order_id", "unit_index", "rig_id")

    def __str__(self) -> str:
        return f"Order {self.order_id} unit {self.unit_index} -> rig {self.rig_id} ({self.reserved_hashrate_ths} TH/s)"


class VirtualMinerModule(BaseModel):
    """A module actually installed on a miner."""

    miner = models.ForeignKey(VirtualMiner, on_delete=models.CASCADE, related_name="installed_modules")
    module = models.ForeignKey(HardwareModule, on_delete=models.PROTECT, related_name="installations")
    order = models.ForeignKey(
        "orders.Order", null=True, blank=True, on_delete=models.SET_NULL, related_name="installed_modules"
    )

    quantity = models.PositiveSmallIntegerField(default=1)
    installed_at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=12, choices=(("installed", "Installed"), ("removed", "Removed"), ("failed", "Failed")),
        default="installed",
    )

    price_paid = UnsignedCryptoAmountField(default=ZERO)
    price_paid_asset = models.ForeignKey(
        "pricing.Asset", null=True, blank=True, on_delete=models.PROTECT, related_name="module_purchases"
    )
    ledger_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="module_purchases"
    )

    # Snapshot of the module's effect at install time. If the catalogue row is
    # repriced or rebalanced later, existing installations must keep the effect
    # the customer actually bought.
    hashrate_bonus_ths_at_install = HashrateField(default=ZERO)
    power_delta_w_at_install = PowerField(default=ZERO)
    efficiency_multiplier_at_install = models.DecimalField(max_digits=6, decimal_places=4, default=1)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gte=1), name="module_qty_positive")]
        indexes = [models.Index(fields=["miner", "status"], name="vmm_miner_status_idx")]
        ordering = ("-installed_at",)

    def __str__(self) -> str:
        return f"{self.module_id} x{self.quantity} on {self.miner_id}"


class MinerEventType(models.TextChoices):
    PROVISIONED = "provisioned", "Provisioned"
    STARTED = "started", "Started mining"
    PAUSED = "paused", "Paused"
    RESUMED = "resumed", "Resumed"
    MODULE_INSTALLED = "module_installed", "Upgrade installed"
    MODULE_REMOVED = "module_removed", "Upgrade removed"
    HASHRATE_CHANGED = "hashrate_changed", "Effective hashrate changed"
    RENEWED = "renewed", "Term renewed"
    EXPIRED = "expired", "Term expired"
    TERMINATED = "terminated", "Terminated"
    SUSPENDED = "suspended", "Suspended by platform"
    RIG_REALLOCATED = "rig_reallocated", "Backing rig changed"


class MinerEvent(BaseModel):
    """Append-only history of everything that happened to a miner.

    The customer-facing timeline and the support tooling both read from this.
    It is also what answers "why were my earnings lower on Tuesday" - the answer
    is usually a rig reallocation or a maintenance window, and both are here.
    """

    miner = models.ForeignKey(VirtualMiner, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=24, choices=MinerEventType.choices, db_index=True)
    description = models.CharField(max_length=255, blank=True, default="")
    data = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="miner_events", help_text="Null for system-generated events.",
    )
    visible_to_customer = models.BooleanField(default=True)

    class Meta:
        indexes = [models.Index(fields=["miner", "-created_at"], name="miner_event_timeline_idx")]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.event_type} @ {self.created_at:%Y-%m-%d %H:%M}"
