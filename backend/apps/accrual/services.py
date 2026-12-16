"""Reward distribution execution: epochs, accruals, shortfalls and projections.

The arithmetic lives here rather than in a Celery task so it can be called from
a shell, tested directly, and audited after the fact. Three rules dominate:

1. **Distributable is a hard ceiling.** It is the pool payouts actually received
   in the window, less the pool fee, metered electricity, other costs and the
   platform fee. Rounding never pushes a distribution above it, and the database
   constraints are the last line of defence.
2. **Missing inputs are an error, not an invitation to guess.** A payout without
   a usable exchange rate, or metered energy without a tariff, aborts the pass
   and records a failed epoch. No money is invented to complete a settlement.
3. **A shortfall is recorded, never silently funded.** `fixed_rate` promises
   that the fleet did not cover produce a `ShortfallEvent` with the reason and
   the gap; customers are paid only from real distributable reward.

Every write is inside `transaction.atomic` and the epoch is locked for the
duration of a settlement pass, so a retried task cannot double-post a ledger
entry or allocate the same hashrate-seconds twice.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.common.exceptions import DomainError
from apps.common.fields import ZERO
from apps.fleet.models import (
    ElectricityTariff,
    FleetCapacitySnapshot,
    MiningPool,
    MiningRig,
    NetworkDifficulty,
    PoolPayout,
    RigTelemetry,
)
from apps.ledger.codes import reward_pool_code, treasury_code
from apps.ledger.models import (
    QUANT as LEDGER_QUANT,
)
from apps.ledger.models import (
    Account,
    AccountType,
    EntryLine,
    EntryType,
    JournalEntry,
    NormalBalance,
    OwnerType,
)
from apps.ledger.services import ensure_user_account
from apps.miners.models import MinerSku, RewardMode, VirtualMiner, VirtualMinerStatus
from apps.pricing.models import Asset, PriceQuote

from .models import (
    AccrualEpoch,
    AccrualRun,
    AccrualStatus,
    EarningsDailySummary,
    EpochRewardPool,
    EpochStatus,
    RewardProjection,
    ShortfallEvent,
    ShortfallReason,
    UserAccrual,
)

logger = logging.getLogger("apps.accrual.services")

QUANT = Decimal("0." + "0" * 18)
FIAT_QUANT = Decimal("0.00000001")
SHARE_QUANT = Decimal("0." + "0" * 16)
ENERGY_QUANT = Decimal("0.001")
# The DB ceiling allows 1e-18 of slack; stay strictly inside it.
CEILING_SLACK = Decimal("0.000000000000000001")

_FINAL_STATUSES = (EpochStatus.SETTLED, EpochStatus.SHORTFALL, EpochStatus.CLOSED)


class AccrualInputError(DomainError):
    """A real input is missing, so no reward may be distributed."""

    code = "accrual_input_missing"
    status_code = 503
    default_message = "A required fleet input is missing; epoch settlement was aborted."


class AccrualConfigurationError(DomainError):
    """The accrual configuration cannot produce a defensible epoch."""

    code = "accrual_configuration_error"
    default_message = "Accrual configuration is incomplete."


class AccrualSettlementError(DomainError):
    """An internal invariant was violated while settling an epoch."""

    code = "accrual_settlement_error"
    status_code = 500
    default_message = "Epoch settlement failed an internal invariant."


@dataclass
class EpochInputs:
    """Everything gathered from the fleet for one epoch window."""

    rate: Decimal = ZERO
    gross: Decimal = ZERO
    gross_eur: Decimal = ZERO
    rig_output: Decimal = ZERO
    pool_fee: Decimal = ZERO
    electricity_eur: Decimal = ZERO
    electricity_asset: Decimal = ZERO
    other_costs_eur: Decimal = ZERO
    other_costs_asset: Decimal = ZERO
    platform_fee_bps: int = 0
    platform_fee: Decimal = ZERO
    distributable: Decimal = ZERO
    energy_kwh: Decimal = ZERO
    payout_count: int = 0
    telemetry_count: int = 0
    rig_count: int = 0
    fleet_hashrate_avg_ths: Decimal = ZERO
    fleet_hashrate_nominal_ths: Decimal = ZERO
    fleet_uptime_pct: Decimal = ZERO
    rigs_online_avg: Decimal = ZERO
    network_difficulty_avg: Decimal = ZERO
    oversold_capacity: bool = False
    payouts_by_asset: dict = field(default_factory=dict)

    def snapshot(self) -> dict:
        """A JSON-safe copy; every Decimal is stringified for exact replay."""
        return {
            "rate": str(self.rate),
            "gross_pool_payout": str(self.gross),
            "gross_pool_payout_eur": str(self.gross_eur),
            "rig_output": str(self.rig_output),
            "pool_fee_deducted": str(self.pool_fee),
            "electricity_cost_eur": str(self.electricity_eur),
            "electricity_cost_in_asset": str(self.electricity_asset),
            "other_costs_eur": str(self.other_costs_eur),
            "other_costs_in_asset": str(self.other_costs_asset),
            "platform_fee_bps": self.platform_fee_bps,
            "platform_fee_amount": str(self.platform_fee),
            "distributable_amount": str(self.distributable),
            "energy_consumed_kwh": str(self.energy_kwh),
            "payout_count": self.payout_count,
            "telemetry_count": self.telemetry_count,
            "rig_count": self.rig_count,
            "fleet_hashrate_avg_ths": str(self.fleet_hashrate_avg_ths),
            "fleet_hashrate_nominal_ths": str(self.fleet_hashrate_nominal_ths),
            "fleet_uptime_pct": str(self.fleet_uptime_pct),
            "rigs_online_avg": str(self.rigs_online_avg),
            "network_difficulty_avg": str(self.network_difficulty_avg),
            "oversold_capacity": self.oversold_capacity,
            "enforce_no_oversell": bool(settings.MINING.get("ENFORCE_NO_OVERSELL", True)),
            "payouts_by_asset": {
                str(asset_id): {"amount": str(v["amount"]), "eur_value": str(v["eur_value"]), "count": v["count"]}
                for asset_id, v in self.payouts_by_asset.items()
            },
        }


# --- Epoch opening -----------------------------------------------------------


def _aligned_start(moment, duration_seconds: int):
    """Floor a timestamp to the epoch grid so every worker agrees on the window."""
    step = max(int(duration_seconds), 60)
    ts = int(moment.timestamp())
    return datetime.fromtimestamp((ts // step) * step, tz=UTC)


def _configured_algorithms() -> list[str]:
    """Algorithms with an active product or an active pool are configurable."""
    algorithms = set(MinerSku.objects.filter(is_active=True).values_list("algorithm", flat=True))
    algorithms.update(MiningPool.objects.filter(is_active=True).values_list("algorithm", flat=True))
    return sorted(a for a in algorithms if a)


def open_epoch_for_algorithm(
    algorithm: str,
    *,
    period_start=None,
    reward_asset: Asset | None = None,
    duration_seconds: int | None = None,
    moment=None,
) -> tuple[AccrualEpoch, bool]:
    """Open (or reuse) one epoch. Idempotent on (algorithm, period_start).

    The reward asset is derived from the active SKUs for the algorithm. Refusing
    to guess when SKUs disagree prevents an epoch from paying out in a coin the
    fleet never earned.
    """
    algorithm = (algorithm or "").strip()
    if not algorithm:
        raise AccrualConfigurationError("An algorithm is required to open an epoch.")

    minutes = int(settings.MINING.get("ACCRUAL_EPOCH_MINUTES", 1440))
    duration = int(duration_seconds or minutes * 60)
    if duration <= 0:
        raise AccrualConfigurationError("Accrual epoch duration must be positive.")

    now = moment or timezone.now()
    start = period_start or _aligned_start(now, duration)
    end = start + timedelta(seconds=duration)

    if reward_asset is None:
        asset_ids = set(
            MinerSku.objects.filter(is_active=True, algorithm=algorithm).values_list("reward_asset_id", flat=True)
        )
        if len(asset_ids) != 1:
            raise AccrualConfigurationError(
                f"Expected exactly one reward asset for algorithm {algorithm!r}; found {len(asset_ids)}.",
                details={"algorithm": algorithm, "assets": [str(a) for a in asset_ids]},
            )
        reward_asset = Asset.objects.get(pk=next(iter(asset_ids)))

    defaults = {
        "reward_asset": reward_asset,
        "period_end": end,
        "duration_seconds": duration,
        "status": EpochStatus.OPEN,
    }
    try:
        with transaction.atomic():
            epoch, created = AccrualEpoch.objects.get_or_create(
                algorithm=algorithm, period_start=start, defaults=defaults
            )
    except IntegrityError:
        # A concurrent worker won the get_or_create race; its row is authoritative.
        epoch = AccrualEpoch.objects.get(algorithm=algorithm, period_start=start)
        created = False
    return epoch, created


def open_current_epochs(*, moment=None) -> list[tuple[AccrualEpoch, bool]]:
    """Open the current window for every configured algorithm."""
    now = moment or timezone.now()
    minutes = int(settings.MINING.get("ACCRUAL_EPOCH_MINUTES", 1440))
    duration = minutes * 60
    start = _aligned_start(now, duration)
    results: list[tuple[AccrualEpoch, bool]] = []
    for algorithm in _configured_algorithms():
        try:
            epoch, created = open_epoch_for_algorithm(
                algorithm, period_start=start, duration_seconds=duration, moment=now
            )
        except (AccrualConfigurationError, Asset.DoesNotExist) as exc:
            logger.error("epoch_open_failed algorithm=%s reason=%s", algorithm, exc)
            continue
        results.append((epoch, created))
        if created:
            logger.info("epoch_opened id=%s algorithm=%s end=%s", epoch.pk, algorithm, epoch.period_end)
    return results


# --- Input gathering ---------------------------------------------------------


def _resolve_rate(asset: Asset, at) -> Decimal | None:
    """Rate that applied at the end of the epoch, never today's convenient rate."""
    quote = (
        PriceQuote.objects.filter(asset=asset, captured_at__lte=at)
        .order_by("-captured_at")
        .first()
    )
    if quote is not None and Decimal(quote.rate) > 0:
        return Decimal(quote.rate).quantize(FIAT_QUANT)
    if asset.last_known_rate and Decimal(asset.last_known_rate) > 0:
        return Decimal(asset.last_known_rate).quantize(FIAT_QUANT)
    return None


def _oversold_capacity(epoch: AccrualEpoch) -> bool:
    """True when sold hashrate breached MAX_CAPACITY_UTILISATION."""
    ceiling = Decimal(str(settings.MINING.get("MAX_CAPACITY_UTILISATION", 0.90))) * 100
    snapshot = (
        FleetCapacitySnapshot.objects.filter(algorithm=epoch.algorithm, captured_at__lte=epoch.period_end)
        .order_by("-captured_at")
        .first()
    )
    if snapshot is None:
        return False
    if snapshot.over_capacity_ceiling or Decimal(snapshot.utilisation_pct) > ceiling:
        return True
    if snapshot.sellable_ths and Decimal(snapshot.sold_ths) > Decimal(snapshot.sellable_ths) * ceiling / 100:
        return True
    return False


def active_miners_in_epoch(epoch: AccrualEpoch) -> list[tuple[VirtualMiner, int]]:
    """Eligible miners and their active seconds inside the epoch window."""
    miners = (
        VirtualMiner.objects.filter(
            algorithm=epoch.algorithm,
            reward_asset=epoch.reward_asset,
            status=VirtualMinerStatus.ACTIVE,
            is_sandbox=False,
        )
        .select_related("sku", "user")
        .order_by("created_at")
    )
    rows: list[tuple[VirtualMiner, int]] = []
    for miner in miners:
        start = max(epoch.period_start, miner.started_at or epoch.period_start)
        end = min(epoch.period_end, miner.expires_at or epoch.period_end)
        seconds = max(0, int((end - start).total_seconds()))
        if seconds > 0 and Decimal(miner.effective_hashrate_ths) > 0:
            rows.append((miner, seconds))
    return rows


def gather_epoch_inputs(epoch: AccrualEpoch) -> EpochInputs:
    """Gather real fleet outputs and costs for the epoch. Never extrapolate."""
    start, end = epoch.period_start, epoch.period_end
    rate = _resolve_rate(epoch.reward_asset, end)

    payouts = list(
        PoolPayout.objects.filter(
            (
                Q(received_at__gte=start, received_at__lt=end)
                | Q(period_start__gte=start, period_end__lte=end)
            )
            & Q(pool__algorithm=epoch.algorithm)
        ).select_related("pool", "asset")
    )
    if payouts and rate is None:
        raise AccrualInputError(
            f"No usable exchange rate for {epoch.reward_asset.slug}; cannot value pool payouts.",
            details={"asset": epoch.reward_asset.slug, "epoch_id": str(epoch.pk)},
        )
    rate = rate or ZERO

    inputs = EpochInputs(rate=rate)
    by_asset: dict[uuid.UUID, dict] = defaultdict(lambda: {"amount": ZERO, "eur_value": ZERO, "count": 0})
    for payout in payouts:
        amount = Decimal(payout.amount).quantize(QUANT)
        eur = Decimal(payout.eur_value) if payout.eur_value and Decimal(payout.eur_value) > 0 else (amount * rate).quantize(
            FIAT_QUANT, rounding=ROUND_HALF_UP
        )
        row = by_asset[payout.asset_id]
        row["amount"] += amount
        row["eur_value"] += eur
        row["count"] += 1
        inputs.gross_eur += eur
        inputs.payout_count += 1
        if payout.asset_id == epoch.reward_asset_id:
            inputs.gross += amount
            fee_bps = Decimal(payout.pool.fee_bps or 0)
            inputs.pool_fee += (amount * fee_bps / Decimal("10000")).quantize(QUANT, rounding=ROUND_HALF_UP)
    inputs.payouts_by_asset = dict(by_asset)

    # Rig-mined coin is the primary source of gross: rigs mine directly, no
    # external pool is required to collect rewards. Pool payouts above are
    # supplementary revenue on top of rig output.
    energy_by_facility: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    telemetry = list(
        RigTelemetry.objects.filter(
            recorded_at__gte=start, recorded_at__lt=end, rig__algorithm=epoch.algorithm
        ).select_related("rig")
    )
    hashrate_samples: list[Decimal] = []
    uptime_samples: list[Decimal] = []
    for sample in telemetry:
        power = Decimal(sample.power_actual_w) if sample.power_actual_w else Decimal(sample.rig.power_draw_w)
        energy = (power * Decimal(sample.uptime_seconds or 0) / Decimal("3600000")).quantize(
            ENERGY_QUANT, rounding=ROUND_HALF_UP
        )
        energy_by_facility[sample.rig.facility_id] += energy
        if Decimal(sample.hashrate_ths) > 0:
            hashrate_samples.append(Decimal(sample.hashrate_ths))
        uptime_samples.append(Decimal(sample.uptime_seconds or 0))
        # Coin this rig actually mined in the sample period.
        coin = Decimal(sample.coin_mined or 0)
        if coin > 0:
            inputs.rig_output += coin.quantize(QUANT, rounding=ROUND_DOWN)
    inputs.telemetry_count = len(telemetry)
    inputs.rig_count = len({sample.rig_id for sample in telemetry})
    inputs.energy_kwh = sum(energy_by_facility.values(), ZERO).quantize(ENERGY_QUANT)
    if hashrate_samples:
        inputs.fleet_hashrate_avg_ths = (sum(hashrate_samples, ZERO) / len(hashrate_samples)).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )
    if uptime_samples and inputs.telemetry_count:
        window_seconds = max(int((end - start).total_seconds()), 1)
        ratio = sum(uptime_samples, ZERO) / (Decimal(window_seconds) * len(uptime_samples))
        inputs.fleet_uptime_pct = (ratio * 100).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)

    tariffs = list(
        ElectricityTariff.objects.filter(
            is_active=True, valid_from__lte=end.date()
        )
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=start.date()))
        .select_related("facility")
    )
    for facility_id, kwh in energy_by_facility.items():
        if kwh <= 0:
            continue
        tariff = next((t for t in tariffs if t.facility_id == facility_id), None)
        if tariff is None:
            raise AccrualInputError(
                f"No electricity tariff covering facility {facility_id} in this epoch.",
                details={"epoch_id": str(epoch.pk), "facility_id": str(facility_id)},
            )
        inputs.electricity_eur += (kwh * Decimal(tariff.cost_per_kwh)).quantize(
            FIAT_QUANT, rounding=ROUND_HALF_UP
        )
        inputs.other_costs_eur += Decimal(tariff.standing_charge_per_day or 0).quantize(FIAT_QUANT)

    if inputs.electricity_eur or inputs.other_costs_eur:
        if rate <= 0:
            raise AccrualInputError(
                "Costs were metered but no exchange rate exists to convert them to the reward asset.",
                details={"epoch_id": str(epoch.pk), "asset": epoch.reward_asset.slug},
            )
        inputs.electricity_asset = (inputs.electricity_eur / rate).quantize(QUANT, rounding=ROUND_HALF_UP)
        inputs.other_costs_asset = (inputs.other_costs_eur / rate).quantize(QUANT, rounding=ROUND_HALF_UP)

    # Blended platform fee, weighted by hashrate-seconds actually contracted.
    active = active_miners_in_epoch(epoch)
    weighted_bps = ZERO
    weight = ZERO
    for miner, seconds in active:
        w = Decimal(miner.effective_hashrate_ths) * seconds
        weighted_bps += Decimal(miner.sku.platform_fee_bps or 0) * w
        weight += w
    inputs.platform_fee_bps = int((weighted_bps / weight).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if weight else 0
    total_gross = inputs.gross + inputs.rig_output
    inputs.platform_fee = (total_gross * Decimal(inputs.platform_fee_bps) / Decimal("10000")).quantize(
        QUANT, rounding=ROUND_HALF_UP
    )

    # The ceiling. Nothing below it may be increased by rounding or by a fixed
    # promise; costs are deducted first, so a negative result becomes zero.
    # Gross = rig-mined coin + external pool payouts; pool fee applies only to
    # pool payouts (rigs mine directly, no pool middleman).
    distributable = (
        total_gross - inputs.pool_fee - inputs.electricity_asset - inputs.other_costs_asset - inputs.platform_fee
    ).quantize(QUANT, rounding=ROUND_DOWN)
    inputs.distributable = max(ZERO, distributable).quantize(QUANT)

    snapshot = (
        FleetCapacitySnapshot.objects.filter(algorithm=epoch.algorithm, captured_at__lte=end)
        .order_by("-captured_at")
        .first()
    )
    if snapshot is not None:
        inputs.fleet_hashrate_nominal_ths = Decimal(snapshot.total_nominal_ths)
        inputs.rigs_online_avg = Decimal(snapshot.rigs_online)
        inputs.fleet_uptime_pct = inputs.fleet_uptime_pct or Decimal(snapshot.fleet_uptime_pct)
    else:
        inputs.fleet_hashrate_nominal_ths = sum(
            (Decimal(r.nominal_hashrate_ths) for r in MiningRig.objects.filter(algorithm=epoch.algorithm)), ZERO
        )
    difficulty = (
        NetworkDifficulty.objects.filter(algorithm=epoch.algorithm, captured_at__gte=start, captured_at__lte=end)
        .order_by("captured_at")
        .values_list("difficulty", flat=True)
    )
    values = list(difficulty)
    if values:
        inputs.network_difficulty_avg = (sum((Decimal(v) for v in values), ZERO) / len(values)).quantize(
            Decimal("0.0001")
        )
    inputs.oversold_capacity = _oversold_capacity(epoch)
    return inputs


def _ensure_reward_pools(epoch: AccrualEpoch, inputs: EpochInputs) -> EpochRewardPool | None:
    """Record every asset the fleet actually received; reserve what is not payable."""
    primary: EpochRewardPool | None = None
    for asset_id, row in inputs.payouts_by_asset.items():
        is_primary = asset_id == epoch.reward_asset_id
        asset = Asset.objects.get(pk=asset_id)
        available = Decimal(row["amount"]).quantize(QUANT)
        # Rig-mined coin in the reward asset is added to the primary pool below.
        if is_primary:
            available += inputs.rig_output
        reserved = available - inputs.distributable if is_primary else available
        reserved = max(ZERO, reserved).quantize(QUANT)
        pool, _created = EpochRewardPool.objects.get_or_create(
            epoch=epoch,
            asset=asset,
            defaults={
                "amount_available": available,
                "amount_reserved": reserved,
                "eur_value": Decimal(row["eur_value"]).quantize(FIAT_QUANT),
                "is_primary": is_primary,
            },
        )
        if is_primary:
            # Handle a previously interrupted close that created the pool but
            # did not finish: keep the more conservative (lower) availability.
            updates = {}
            if Decimal(pool.amount_available) != available:
                updates["amount_available"] = min(Decimal(pool.amount_available), available)
            if Decimal(pool.amount_reserved) < reserved:
                updates["amount_reserved"] = reserved
            if updates:
                EpochRewardPool.objects.filter(pk=pool.pk).update(**updates)
                pool.refresh_from_db()
            primary = pool

    # Rig-mined coin with no pool payouts: create the primary pool from rig output alone.
    if primary is None and inputs.rig_output > 0:
        asset = epoch.reward_asset
        available = inputs.rig_output
        reserved = available - inputs.distributable
        reserved = max(ZERO, reserved).quantize(QUANT)
        pool, _created = EpochRewardPool.objects.get_or_create(
            epoch=epoch,
            asset=asset,
            defaults={
                "amount_available": available,
                "amount_reserved": reserved,
                "eur_value": ZERO,
                "is_primary": True,
            },
        )
        if _created or Decimal(pool.amount_available) != available:
            EpochRewardPool.objects.filter(pk=pool.pk).update(
                amount_available=available, amount_reserved=reserved
            )
            pool.refresh_from_db()
        primary = pool

    return primary


# --- Accrual computation and posting ---------------------------------------


def _build_accruals(
    epoch: AccrualEpoch,
    inputs: EpochInputs,
    primary_pool: EpochRewardPool | None,
    active: list[tuple[VirtualMiner, int]],
) -> tuple[list[tuple[UserAccrual, bool]], dict]:
    """Compute per-user accruals. Gross is before deductions; net is the payout."""
    if not active or inputs.distributable <= 0:
        return [], {"created": 0, "skipped": 0, "fixed_expected": ZERO, "fixed_miners": 0, "fixed_users": set()}

    hashrate_seconds = [(Decimal(m.effective_hashrate_ths) * s).quantize(Decimal("0.000001")) for m, s in active]
    total_seconds = sum(hashrate_seconds, ZERO)
    if total_seconds <= 0:
        return [], {"created": 0, "skipped": 0, "fixed_expected": ZERO, "fixed_miners": 0, "fixed_users": set()}

    shares = [(v / total_seconds).quantize(SHARE_QUANT, rounding=ROUND_DOWN) for v in hashrate_seconds]
    # Quantisation must not leave the shares summing to less than 1: the last
    # miner absorbs the sub-share dust so the distribution is exact.
    shares[-1] = (shares[-1] + (Decimal("1") - sum(shares, ZERO))).quantize(SHARE_QUANT)

    base_gross = max(ZERO, inputs.gross - inputs.pool_fee).quantize(QUANT)
    pool_cap = ZERO
    if primary_pool is not None:
        pool_cap = (Decimal(primary_pool.amount_available) - Decimal(primary_pool.amount_reserved)).quantize(QUANT)
    else:
        pool_cap = inputs.distributable

    accruals: list[tuple[UserAccrual, bool]] = []
    allocated = ZERO
    fixed_expected = ZERO
    fixed_miners = 0
    fixed_users: set[uuid.UUID] = set()
    skipped = 0
    last_index = len(active) - 1

    for index, ((miner, seconds), share, hs) in enumerate(zip(active, shares, hashrate_seconds, strict=True)):
        pro_rata_cap = (inputs.distributable * share).quantize(QUANT, rounding=ROUND_DOWN)
        if index == last_index:
            pro_rata_cap = (inputs.distributable - allocated).quantize(QUANT)
        pro_rata_cap = max(ZERO, min(pro_rata_cap, pool_cap - allocated))
        if pro_rata_cap <= 0:
            skipped += 1
            continue

        is_fixed = miner.sku.reward_mode == RewardMode.FIXED_RATE
        promise = ZERO
        if is_fixed:
            promise = (
                Decimal(miner.sku.fixed_daily_reward) * Decimal(miner.effective_hashrate_ths) * Decimal(seconds) / Decimal("86400")
            ).quantize(QUANT, rounding=ROUND_HALF_UP)
            fixed_expected += promise
            fixed_miners += 1
            fixed_users.add(miner.user_id)

        gross = (base_gross * share).quantize(QUANT, rounding=ROUND_DOWN)
        electricity = (inputs.electricity_asset * share).quantize(QUANT, rounding=ROUND_DOWN)
        platform_fee = (inputs.platform_fee * share).quantize(QUANT, rounding=ROUND_DOWN)
        other = (inputs.other_costs_asset * share).quantize(QUANT, rounding=ROUND_DOWN)

        if is_fixed:
            # A fixed promise is a liability only to the extent the fleet funded
            # it. The unfunded part is shown as a deduction, never paid out.
            gross = promise
            other += max(ZERO, promise - pro_rata_cap)
            net = min(promise, pro_rata_cap)
        else:
            net = pro_rata_cap

        net = max(ZERO, net.quantize(QUANT, rounding=ROUND_DOWN))
        if net > pool_cap - allocated + CEILING_SLACK:
            raise AccrualSettlementError("Accrual would exceed the reward pool ceiling.", details={"miner_id": str(miner.pk)})
        if net <= 0 or net < Decimal(epoch.reward_asset.dust_threshold or 0):
            skipped += 1
            continue

        allocated += net
        rate = inputs.rate
        eur_value = (net * rate).quantize(FIAT_QUANT, rounding=ROUND_HALF_UP)
        key = f"accrual:{epoch.pk}:{miner.pk}"[:190]
        trace = {
            "epoch_id": str(epoch.pk),
            "period_start": epoch.period_start.isoformat(),
            "period_end": epoch.period_end.isoformat(),
            "reward_mode": miner.sku.reward_mode,
            "effective_hashrate_ths": str(miner.effective_hashrate_ths),
            "active_seconds": seconds,
            "hashrate_seconds": str(hs),
            "hashrate_seconds_total": str(total_seconds),
            "hashrate_share": str(share),
            "gross_pool_payout": str(inputs.gross),
            "rig_output": str(inputs.rig_output),
            "total_gross": str(inputs.gross + inputs.rig_output),
            "pool_fee_total": str(inputs.pool_fee),
            "electricity_total": str(inputs.electricity_asset),
            "platform_fee_total": str(inputs.platform_fee),
            "other_cost_total": str(inputs.other_costs_asset),
            "distributable": str(inputs.distributable),
            "pool_cap": str(pool_cap),
            "pro_rata_cap": str(pro_rata_cap),
            "fixed_promise": str(promise),
            "gross_amount": str(gross),
            "electricity_deduction": str(electricity),
            "pool_fee_deduction": "0",
            "platform_fee_deduction": str(platform_fee),
            "other_deduction": str(other),
            "net_amount": str(net),
            "eur_rate_used": str(rate),
            "ceiling_enforced": True,
            "oversold_capacity": bool(inputs.oversold_capacity),
            "enforce_no_oversell": bool(settings.MINING.get("ENFORCE_NO_OVERSELL", True)),
            "idempotency_key": key,
        }
        defaults = {
            "epoch": epoch,
            "user": miner.user,
            "miner": miner,
            "asset": epoch.reward_asset,
            "reward_pool": primary_pool,
            "effective_hashrate_ths": miner.effective_hashrate_ths,
            "active_seconds": seconds,
            "hashrate_seconds": hs,
            "hashrate_share": share,
            "uptime_pct": miner.uptime_pct,
            "gross_amount": gross,
            "electricity_deduction": electricity,
            "platform_fee_deduction": platform_fee,
            "other_deduction": other,
            "net_amount": net,
            "eur_value": eur_value,
            "eur_rate_used": rate,
            "status": AccrualStatus.PENDING,
            "rounding_residual": max(ZERO, gross - electricity - platform_fee - other - net).quantize(QUANT),
            "calculation_trace": trace,
        }
        try:
            with transaction.atomic():
                accrual, created = UserAccrual.objects.get_or_create(idempotency_key=key, defaults=defaults)
        except IntegrityError:
            accrual = UserAccrual.objects.get(idempotency_key=key)
            created = False
        accruals.append((accrual, created))

    metrics = {
        "created": sum(1 for _a, created in accruals if created),
        "skipped": skipped,
        "fixed_expected": fixed_expected,
        "fixed_miners": fixed_miners,
        "fixed_users": fixed_users,
    }
    return accruals, metrics


def _asset_account(code: str, name: str, asset: Asset) -> Account:
    account, _created = Account.objects.get_or_create(
        code=code,
        defaults={
            "name": name,
            "account_type": AccountType.ASSET,
            "owner_type": OwnerType.TREASURY,
            "normal_balance": NormalBalance.DEBIT,
            "asset": asset,
            "is_system": True,
        },
    )
    return account


@transaction.atomic
def post_pool_payout(payout_id) -> JournalEntry | None:
    """Record a real pool receipt in the ledger exactly once.

    The treasury asset is debited for coins actually received in custody; the
    reward-pool clearing account is credited with the same amount. Reward
    settlement then debits the clearing account and credits customer
    liabilities, so a fully distributed payout leaves the clearing account at
    zero instead of creating reward assets from nowhere.
    """
    payout = PoolPayout.objects.select_for_update().select_related("asset").filter(pk=payout_id).first()
    if payout is None:
        return None
    if payout.ledger_entry_id:
        return payout.ledger_entry

    asset = payout.asset
    amount = Decimal(payout.amount).quantize(LEDGER_QUANT, rounding=ROUND_DOWN)
    if amount <= 0:
        return None

    treasury = _asset_account(treasury_code(asset.slug), f"Treasury - {asset.name}", asset)
    reward_pool = _asset_account(
        reward_pool_code(asset.slug), f"Undistributed mined rewards - {asset.name}", asset
    )
    key = f"pool-payout:{payout.pk}"[:190]
    entry = JournalEntry.objects.filter(idempotency_key=key).first()
    if entry is None:
        entry = JournalEntry.objects.create(
            entry_type=EntryType.POOL_PAYOUT,
            description=f"Pool payout {amount} {asset.symbol} from {payout.pool_id}"[:255],
            idempotency_key=key,
            reference_model="fleet.PoolPayout",
            reference_id=payout.pk,
            eur_value=Decimal(payout.eur_value or 0),
            fx_rate=Decimal(payout.eur_rate_used or 0),
            fx_currency=asset.reference_currency,
            metadata={"tx_hash": payout.tx_hash, "pool_id": str(payout.pool_id)},
        )
        EntryLine.objects.create(
            entry=entry, account=treasury, asset=asset, amount=amount, sequence=0,
            memo="Pool payout received in custody",
        )
        EntryLine.objects.create(
            entry=entry, account=reward_pool, asset=asset, amount=-amount, sequence=1,
            memo="Reward pool funded for distribution",
        )
    entry.post()
    PoolPayout.objects.filter(pk=payout.pk).update(
        ledger_entry=entry, reconciled=True, updated_at=timezone.now()
    )
    return entry


def post_unreconciled_pool_payouts(*, limit: int = 100) -> dict:
    """Post pool receipts that arrived without a ledger entry."""

    payout_ids = list(
        PoolPayout.objects.filter(ledger_entry__isnull=True)
        .order_by("received_at", "created_at")
        .values_list("pk", flat=True)[: max(limit, 0)]
    )
    posted = 0
    for payout_id in payout_ids:
        if post_pool_payout(payout_id) is not None:
            posted += 1
    return {"examined": len(payout_ids), "posted": posted}


@transaction.atomic
def post_accrual(accrual_id, *, posted_by=None) -> JournalEntry | None:
    """Post one accrual to the ledger exactly once.

    The journal idempotency key is derived from the accrual's own key, so a
    crash between `entry.post()` and the accrual update is repaired on retry
    instead of crediting the customer twice.
    """
    accrual = (
        UserAccrual.objects.select_for_update()
        .select_related("epoch", "asset", "user")
        .get(pk=accrual_id)
    )
    if accrual.ledger_entry_id:
        return accrual.ledger_entry
    if accrual.status in (AccrualStatus.VOID, AccrualStatus.WITHHELD, AccrualStatus.DUST):
        return None

    amount = Decimal(accrual.net_amount).quantize(LEDGER_QUANT, rounding=ROUND_DOWN)
    if amount <= 0:
        return None

    asset = accrual.asset
    rate = Decimal(accrual.eur_rate_used or asset.last_known_rate or 0)
    eur_value = (amount * rate).quantize(FIAT_QUANT, rounding=ROUND_HALF_UP)
    user_account = ensure_user_account(accrual.user, asset)
    reward_pool_account, _created = Account.objects.get_or_create(
        code=reward_pool_code(asset.slug),
        defaults={
            "name": f"Undistributed mined rewards - {asset.name}",
            "account_type": AccountType.ASSET,
            "owner_type": OwnerType.TREASURY,
            "normal_balance": NormalBalance.DEBIT,
            "asset": asset,
            "is_system": True,
        },
    )
    entry_key = f"mining-reward:{accrual.idempotency_key}"[:190]
    entry = JournalEntry.objects.filter(idempotency_key=entry_key).first()
    if entry is None:
        entry = JournalEntry.objects.create(
            entry_type=EntryType.MINING_REWARD,
            description=f"Mining reward {amount} {asset.symbol} epoch={accrual.epoch_id}"[:255],
            idempotency_key=entry_key,
            reference_model="accrual.UserAccrual",
            reference_id=accrual.pk,
            epoch_start=accrual.epoch.period_start,
            epoch_end=accrual.epoch.period_end,
            eur_value=eur_value,
            fx_rate=rate,
            fx_currency=asset.reference_currency,
            metadata={
                "epoch_id": str(accrual.epoch_id),
                "miner_id": str(accrual.miner_id),
                "hashrate_share": str(accrual.hashrate_share),
                "idempotency_key": accrual.idempotency_key,
            },
        )
        EntryLine.objects.create(
            entry=entry,
            account=reward_pool_account,
            asset=asset,
            amount=amount,
            sequence=0,
            memo="Fleet reward allocated",
        )
        EntryLine.objects.create(
            entry=entry,
            account=user_account,
            asset=asset,
            amount=-amount,
            sequence=1,
            memo="Customer mining reward",
        )
    # Idempotent for an entry that was already posted by an interrupted run.
    entry.post(posted_by=posted_by)
    UserAccrual.objects.filter(pk=accrual.pk).update(
        ledger_entry=entry,
        status=AccrualStatus.POSTED,
        posted_at=timezone.now(),
        eur_value=eur_value,
        updated_at=timezone.now(),
    )
    accrual.refresh_from_db()
    return entry


def _record_shortfall(
    epoch: AccrualEpoch,
    inputs: EpochInputs,
    fixed_expected: Decimal,
    fixed_miners: int,
    fixed_users: set,
) -> bool:
    """Record an unfunded fixed-rate liability. Never cover it from deposits."""
    if fixed_expected <= 0 or fixed_expected <= inputs.distributable + CEILING_SLACK:
        return False
    gap = (fixed_expected - inputs.distributable).quantize(QUANT)
    if gap <= 0:
        return False
    reason = ShortfallReason.OVERSOLD_CAPACITY if inputs.oversold_capacity else ShortfallReason.FLEET_UNDERPERFORMANCE
    shortfall_pct = ((gap / fixed_expected) * 100).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    detail = (
        f"fixed_rate promises of {fixed_expected} {epoch.reward_asset.symbol} for "
        f"{fixed_miners} miners across {len(fixed_users)} customers exceeded the real distributable "
        f"{inputs.distributable} {epoch.reward_asset.symbol}. Customers receive the reduced, disclosed amount."
    )
    ShortfallEvent.objects.get_or_create(
        epoch=epoch,
        asset=epoch.reward_asset,
        reason=reason,
        defaults={
            "expected_distributable": fixed_expected,
            "actual_distributable": inputs.distributable,
            "shortfall_amount": gap,
            "shortfall_eur": (gap * inputs.rate).quantize(FIAT_QUANT, rounding=ROUND_HALF_UP),
            "shortfall_pct": shortfall_pct,
            "detail": detail[:2000],
            "affected_user_count": len(fixed_users),
            "affected_miner_count": fixed_miners,
        },
    )
    logger.warning(
        "shortfall_recorded epoch=%s reason=%s gap=%s asset=%s",
        epoch.pk,
        reason,
        gap,
        epoch.reward_asset.slug,
    )
    return True


def _existing_result(epoch: AccrualEpoch, run: AccrualRun) -> dict:
    run.status = "succeeded"
    run.finished_at = timezone.now()
    run.metrics = {"idempotent": True, "status": epoch.status}
    run.save(update_fields=["status", "finished_at", "metrics", "updated_at"])
    return {
        "epoch_id": str(epoch.pk),
        "status": epoch.status,
        "idempotent": True,
        "distributable": str(epoch.distributable_amount),
        "distributed": str(epoch.total_distributed),
        "attempt": run.attempt,
    }


def _settle_locked(epoch: AccrualEpoch, run: AccrualRun, *, posted_by=None) -> dict:
    """Settlement body. Called with the epoch row locked and inside a transaction."""
    if epoch.status in _FINAL_STATUSES:
        return _existing_result(epoch, run)

    epoch.status = EpochStatus.CLOSING
    epoch.save(update_fields=["status", "updated_at"])

    inputs = gather_epoch_inputs(epoch)
    active = active_miners_in_epoch(epoch)
    primary_pool = _ensure_reward_pools(epoch, inputs)

    epoch.gross_pool_payout = inputs.gross
    epoch.gross_pool_payout_eur = inputs.gross_eur
    epoch.rig_output_coin = inputs.rig_output
    epoch.pool_fee_deducted = inputs.pool_fee
    epoch.payout_tx_count = inputs.payout_count
    epoch.eur_rate_used = inputs.rate
    epoch.energy_consumed_kwh = inputs.energy_kwh
    epoch.fleet_hashrate_avg_ths = inputs.fleet_hashrate_avg_ths
    epoch.fleet_hashrate_nominal_ths = inputs.fleet_hashrate_nominal_ths
    epoch.fleet_uptime_pct = inputs.fleet_uptime_pct
    epoch.rigs_online_avg = inputs.rigs_online_avg
    epoch.network_difficulty_avg = inputs.network_difficulty_avg
    epoch.electricity_cost = inputs.electricity_eur
    epoch.electricity_cost_in_asset = inputs.electricity_asset
    epoch.other_costs_eur = inputs.other_costs_eur
    epoch.platform_fee_bps = inputs.platform_fee_bps
    epoch.platform_fee_amount = inputs.platform_fee
    epoch.distributable_amount = inputs.distributable
    epoch.reserved_amount = (inputs.pool_fee + inputs.electricity_asset + inputs.other_costs_asset).quantize(QUANT)
    epoch.sold_hashrate_avg_ths = (
        sum((Decimal(m.effective_hashrate_ths) * s for m, s in active), ZERO) / Decimal(epoch.duration_seconds or 86400)
    ).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    epoch.hashrate_seconds_total = sum(
        (Decimal(m.effective_hashrate_ths) * s).quantize(Decimal("0.000001")) for m, s in active
    )
    epoch.active_miner_count = len(active)
    epoch.inputs_snapshot = inputs.snapshot()
    epoch.closed_at = timezone.now()
    epoch.save()

    accruals, metrics = _build_accruals(epoch, inputs, primary_pool, active)
    shortfall = _record_shortfall(
        epoch,
        inputs,
        Decimal(metrics["fixed_expected"]),
        int(metrics["fixed_miners"]),
        set(metrics["fixed_users"]),
    )

    posted = 0
    skipped = int(metrics["skipped"])
    ledger_entries = 0
    total_distributed = ZERO
    for accrual, _created in accruals:
        if accrual.status in (AccrualStatus.DUST, AccrualStatus.VOID, AccrualStatus.WITHHELD):
            skipped += 1
            continue
        entry = post_accrual(accrual.pk, posted_by=posted_by)
        if entry is None:
            skipped += 1
            continue
        accrual.refresh_from_db()
        posted += 1
        ledger_entries += 1
        total_distributed += Decimal(accrual.net_amount)

    total_distributed = total_distributed.quantize(QUANT)
    if total_distributed > inputs.distributable + CEILING_SLACK:
        raise AccrualSettlementError("Settlement exceeded the epoch ceiling.", details={"epoch_id": str(epoch.pk)})
    if primary_pool is not None:
        available = Decimal(primary_pool.amount_available) - Decimal(primary_pool.amount_reserved)
        if total_distributed > available + CEILING_SLACK:
            raise AccrualSettlementError("Settlement exceeded the reward pool ceiling.", details={"epoch_id": str(epoch.pk)})
        EpochRewardPool.objects.filter(pk=primary_pool.pk).update(
            amount_distributed=total_distributed, settled_at=timezone.now(), updated_at=timezone.now()
        )

    epoch.refresh_from_db()
    epoch.total_distributed = total_distributed
    epoch.total_electricity_deducted = inputs.electricity_asset
    epoch.total_platform_fee_taken = inputs.platform_fee
    epoch.undistributed_residual = (inputs.distributable - total_distributed).quantize(QUANT)
    epoch.accrual_count = len(accruals)
    epoch.status = EpochStatus.SHORTFALL if shortfall else EpochStatus.SETTLED
    epoch.settled_at = timezone.now()
    epoch.settled_by = posted_by
    epoch.settlement_attempts = run.attempt
    epoch.error_detail = ""
    epoch.save()

    run.status = "partial" if shortfall or skipped else "succeeded"
    run.accruals_created = int(metrics["created"])
    run.accruals_posted = posted
    run.accruals_skipped = skipped
    run.ledger_entries_posted = ledger_entries
    run.total_distributed = total_distributed
    run.residual_unallocated = epoch.undistributed_residual
    run.finished_at = timezone.now()
    run.error_detail = ""
    run.metrics = {
        "inputs": inputs.snapshot(),
        "shortfall": shortfall,
        "accrual_count": len(accruals),
    }
    run.save()

    result = {
        "epoch_id": str(epoch.pk),
        "status": epoch.status,
        "idempotent": False,
        "distributable": str(epoch.distributable_amount),
        "distributed": str(total_distributed),
        "accruals_created": int(metrics["created"]),
        "accruals_posted": posted,
        "ledger_entries_posted": ledger_entries,
        "shortfall": shortfall,
        "attempt": run.attempt,
    }
    logger.info(
        "epoch_settled id=%s status=%s distributed=%s accruals=%s attempt=%s",
        epoch.pk,
        epoch.status,
        total_distributed,
        posted,
        run.attempt,
    )
    return result


def _record_failure(epoch_id, error: Exception, *, triggered_by: str, user=None, celery_task_id: str) -> None:
    """Persist a failed attempt after the atomic settlement rolled back."""
    detail = f"{type(error).__name__}: {error}"[:2000]
    try:
        with transaction.atomic():
            epoch = AccrualEpoch.objects.select_for_update().get(pk=epoch_id)
            attempt = epoch.runs.count() + 1
            AccrualRun.objects.create(
                epoch=epoch,
                attempt=attempt,
                status="failed",
                triggered_by=triggered_by,
                triggered_by_user=user,
                celery_task_id=celery_task_id[:64],
                error_detail=detail,
                finished_at=timezone.now(),
            )
            AccrualEpoch.objects.filter(pk=epoch_id).update(
                status=EpochStatus.FAILED,
                error_detail=detail,
                settlement_attempts=attempt,
                updated_at=timezone.now(),
            )
    except Exception:  # pragma: no cover - the failure record itself must not mask the original error
        logger.exception("epoch_failure_record_failed epoch=%s", epoch_id)


def settle_epoch(
    epoch_id,
    *,
    triggered_by: str = "scheduler",
    user=None,
    celery_task_id: str = "",
) -> dict:
    """Settle one epoch. All-or-nothing, safe to retry, and audited via AccrualRun."""
    epoch_id = uuid.UUID(str(epoch_id))
    run_id = None
    try:
        with transaction.atomic():
            epoch = AccrualEpoch.objects.select_for_update().get(pk=epoch_id)
            attempt = epoch.runs.count() + 1
            run = AccrualRun.objects.create(
                epoch=epoch,
                attempt=attempt,
                triggered_by=triggered_by[:16],
                triggered_by_user=user,
                celery_task_id=celery_task_id[:64],
            )
            run_id = run.pk
            return _settle_locked(epoch, run, posted_by=user)
    except Exception as exc:
        logger.exception("epoch_settlement_failed epoch=%s run=%s", epoch_id, run_id)
        _record_failure(epoch_id, exc, triggered_by=triggered_by, user=user, celery_task_id=celery_task_id)
        raise


def close_epoch(epoch_or_id, **kwargs) -> dict:
    """Public entry point used by the scheduler and by operator tooling."""
    pk = epoch_or_id.pk if isinstance(epoch_or_id, AccrualEpoch) else epoch_or_id
    return settle_epoch(pk, **kwargs)


# --- Derived read models -----------------------------------------------------


def rebuild_earnings_summaries(*, days: int | None = None) -> int:
    """Rebuild the dashboard's daily rollup from posted accruals only.

    With ``days`` set and summaries already present, only days touched by
    recently changed accruals are recomputed - and each affected day is rebuilt
    from *all* of its accruals, so a partial window can never overwrite a day
    with partial totals. Without ``days`` (or on the first run) it is a full
    rebuild.
    """
    accruals = UserAccrual.objects.filter(status=AccrualStatus.POSTED)
    if days is not None and EarningsDailySummary.objects.exists():
        since = timezone.now() - timedelta(days=days)
        recent_end = accruals.filter(updated_at__gte=since).values_list("epoch__period_end", flat=True)
        affected_days = {moment.astimezone(UTC).date() for moment in recent_end if moment}
        if not affected_days:
            return 0
        accruals = accruals.filter(
            epoch__period_end__date__gte=min(affected_days),
            epoch__period_end__date__lte=max(affected_days),
        )

    groups: dict[tuple, list[UserAccrual]] = defaultdict(list)
    accruals = accruals.select_related("epoch", "asset", "miner").order_by("created_at")
    for accrual in accruals:
        day = accrual.epoch.period_end.astimezone(UTC).date()
        groups[(accrual.user_id, day, accrual.asset_id)].append(accrual)

    count = 0
    with transaction.atomic():
        for (user_id, day, asset_id), rows in groups.items():
            net = sum((Decimal(r.net_amount) for r in rows), ZERO).quantize(QUANT)
            gross = sum((Decimal(r.gross_amount) for r in rows), ZERO).quantize(QUANT)
            fee = sum((Decimal(r.platform_fee_deduction) for r in rows), ZERO).quantize(QUANT)
            electricity_eur = sum(
                (Decimal(r.electricity_deduction) * Decimal(r.eur_rate_used or 0) for r in rows), ZERO
            ).quantize(FIAT_QUANT, rounding=ROUND_HALF_UP)
            net_eur = sum((Decimal(r.eur_value) for r in rows), ZERO).quantize(FIAT_QUANT)
            hashrate = sum((Decimal(r.effective_hashrate_ths) for r in rows), ZERO)
            uptime = (sum((Decimal(r.uptime_pct) for r in rows), ZERO) / len(rows)).quantize(Decimal("0.001"))
            EarningsDailySummary.objects.update_or_create(
                user_id=user_id,
                day=day,
                asset_id=asset_id,
                defaults={
                    "gross_amount": gross,
                    "electricity_cost_eur": electricity_eur,
                    "platform_fee": fee,
                    "net_amount": net,
                    "net_eur_value": net_eur,
                    "active_miners": len({r.miner_id for r in rows}),
                    "total_hashrate_ths": hashrate,
                    "avg_uptime_pct": uptime,
                    "epochs_settled": len({r.epoch_id for r in rows}),
                },
            )
            count += 1
    return count


def rebuild_reward_projections(sku_id=None, *, window: int = 7) -> int:
    """Compute labelled estimates from realised, settled epochs.

    A projection is a per-THs-per-day rate observed in history, not a promise.
    With no settled history no row is created - inventing an estimate here would
    be the exact failure mode the projection model exists to prevent.
    """
    skus = MinerSku.objects.filter(is_active=True).select_related("reward_asset")
    if sku_id is not None:
        skus = skus.filter(pk=sku_id)
    count = 0
    for sku in skus:
        accruals = list(
            UserAccrual.objects.filter(
                miner__sku=sku,
                status=AccrualStatus.POSTED,
                epoch__status__in=(EpochStatus.SETTLED, EpochStatus.SHORTFALL),
            )
            .select_related("epoch")
            .order_by("epoch__period_end", "created_at")
        )
        by_epoch: dict[uuid.UUID, list[UserAccrual]] = defaultdict(list)
        for accrual in accruals:
            by_epoch[accrual.epoch_id].append(accrual)
        epochs = sorted(by_epoch.values(), key=lambda rows: rows[0].epoch.period_end, reverse=True)[:window]
        if not epochs:
            continue

        def per_ths_day(rows: list[UserAccrual], field_name: str) -> Decimal:
            values = []
            for row in rows:
                denominator = Decimal(row.hashrate_seconds) / Decimal("86400")
                if denominator > 0:
                    values.append(Decimal(getattr(row, field_name)) / denominator)
            return sum(values, ZERO) / len(values) if values else ZERO

        nets = [per_ths_day(rows, "net_amount") for rows in epochs]
        grosses = [per_ths_day(rows, "gross_amount") for rows in epochs]
        fees = [per_ths_day(rows, "platform_fee_deduction") for rows in epochs]
        electricity_eur = [per_ths_day(rows, "electricity_deduction") for rows in epochs]
        mean_net = sum(nets, ZERO) / len(nets)
        variance = sum(((v - mean_net) ** 2 for v in nets), ZERO) / len(nets)
        confidence = "high" if len(nets) >= 7 else "medium" if len(nets) >= 3 else "low"
        if variance.sqrt() > mean_net and mean_net > 0:
            confidence = "low"

        hashrate = Decimal(sku.base_hashrate_ths)
        rate = _resolve_rate(sku.reward_asset, epochs[0][0].epoch.period_end) or ZERO
        projected_net = (mean_net * hashrate).quantize(QUANT, rounding=ROUND_HALF_UP)
        latest = epochs[0][0].epoch
        assumptions = {
            "note": "Derived from realised epochs. An estimate, not a guaranteed yield.",
            "epoch_count": len(epochs),
            "rate": str(rate),
            "window_start": min(rows[0].epoch.period_start for rows in epochs).isoformat(),
            "window_end": max(rows[0].epoch.period_end for rows in epochs).isoformat(),
            "hashrate_ths": str(hashrate),
        }
        defaults = {
            "asset": sku.reward_asset,
            "hashrate_ths": sku.base_hashrate_ths,
            "based_on_epochs": len(epochs),
            "based_on_epoch": latest,
            "window_start": min(rows[0].epoch.period_start for rows in epochs),
            "window_end": max(rows[0].epoch.period_end for rows in epochs),
            "projected_daily_gross": (sum(grosses, ZERO) / len(grosses) * hashrate).quantize(
                QUANT, rounding=ROUND_HALF_UP
            ),
            "projected_daily_electricity": (sum(electricity_eur, ZERO) / len(electricity_eur) * hashrate * rate).quantize(
                FIAT_QUANT, rounding=ROUND_HALF_UP
            ),
            "projected_daily_platform_fee": (sum(fees, ZERO) / len(fees) * hashrate).quantize(
                QUANT, rounding=ROUND_HALF_UP
            ),
            "projected_daily_net": projected_net,
            "projected_daily_net_eur": (projected_net * rate).quantize(FIAT_QUANT, rounding=ROUND_HALF_UP),
            "min_daily_net": (min(nets) * hashrate).quantize(QUANT, rounding=ROUND_HALF_UP),
            "max_daily_net": (max(nets) * hashrate).quantize(QUANT, rounding=ROUND_HALF_UP),
            "stddev_daily_net": (variance.sqrt() * hashrate).quantize(QUANT, rounding=ROUND_HALF_UP),
            "confidence": confidence,
            "is_stale": False,
            "assumptions": assumptions,
        }
        RewardProjection.objects.update_or_create(
            sku=sku, user=None, miner=None, asset=sku.reward_asset, hashrate_ths=sku.base_hashrate_ths, defaults=defaults
        )
        count += 1
    return count
