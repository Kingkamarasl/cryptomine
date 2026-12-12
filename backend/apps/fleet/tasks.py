"""Scheduled fleet-telemetry and capacity tasks.

Both tasks are deliberately evidence-driven. Telemetry is only ever read from
``RigTelemetry`` rows written by a real collector: a missing sample means the rig
is stale, not that it produced zero hashrate. The capacity snapshot is keyed by
(algorithm, captured_at) so a repeated or redelivered run recomputes the same
period instead of silently accumulating snapshots.

``simulate_rig`` is the simulated-physics engine that drives virtual miner
operation when no real rig API is available. It applies the same physics model
as the Antminer X9 Professional Simulator (power/heat/fan/temperature/hashrate
derating, thermal shutdown, accepted/rejected shares, energy accumulation) and
writes one ``RigTelemetry`` row per rig per tick. It is safe to repeat: each run
resumes from the persisted ``sim_state`` and uses the elapsed wall-clock time as
the timestep, so redelivered or delayed runs remain time-accurate.
"""
import logging
import math
import random
from datetime import datetime, timedelta
from decimal import Decimal

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .ingest import ingest_pool as _ingest_pool
from .ingest import poll_rig_collector as _poll_rig_collector
from .models import (
    FleetCapacitySnapshot,
    MiningPool,
    MiningRig,
    NetworkDifficulty,
    RigStatus,
    RigTelemetry,
)

logger = logging.getLogger("apps.fleet.tasks")

ZERO = Decimal("0")
TERMINAL_MINER_STATUSES = ("expired", "terminated")

# Mining profile multipliers: hash, power, heat relative to nameplate.
# Mirrors the Antminer X9 simulator's eco/normal/turbo profiles.
MODES = {
    "eco": {"hash": 0.72, "power": 0.76, "heat": 0.82},
    "normal": {"hash": 1.00, "power": 1.00, "heat": 1.00},
    "turbo": {"hash": 1.18, "power": 1.27, "heat": 1.38},
}

# Physics constants (X9 simulator values).
IDLE_LOAD = 0.38          # Load when powered on but not hashing
FAN_APPROACH_RATE = 1.8   # How fast fan speed approaches target (per second)
TEMP_APPROACH_RATE = 0.20 # How fast temperature approaches base (per second)
HASHRATE_APPROACH_RATE = 2.1  # How fast hashrate approaches target (per second)
POWER_APPROACH_RATE = 1.7   # How fast power approaches target (per second)
DERATE_THRESHOLD_C = 78.0   # Temperature above which hashrate derates
DERATE_SLOPE = 0.018        # Derate per degree above threshold
MIN_DERATE = 0.45           # Floor derate multiplier
BOARD_HEALTH_NORMAL = 1.0
BOARD_HEALTH_FAULT = 0.66
FAULT_TEMP_BONUS_C = 13.0   # Extra heat on a faulted hashboard
BOARD_OFFSETS_C = (1.8, -1.1, 0.7)  # Per-hashboard temperature spread
COVER_PENALTY = 1.13        # Heat multiplier when service cover open (not modelled via rig field; kept for reference)
AMBIENT_DEFAULT_C = 25.0    # Default ambient when not overridden
SHARE_RATE_PER_TH = 0.32    # Shares per TH/s per second
ACCEPT_PROBABILITY = 0.992  # Probability a share is accepted
BLOCK_EVENT_PROBABILITY_PER_TH_PER_S = 0.000025  # Rare stochastic block event
FAN_MAX_RPM = 6500          # Max fan RPM for telemetry output


def _parse_dt(value: str | datetime | None) -> datetime | None:
    """Accept ISO strings (Celery-friendly) or datetimes (direct calls)."""
    if value is None or value == "":
        return None
    parsed = parse_datetime(value) if isinstance(value, str) else value
    if parsed is None:
        raise ValueError(f"Invalid ISO datetime: {value!r}")
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def _capacity_ceiling() -> Decimal:
    """Normalise MAX_CAPACITY_UTILISATION to a fraction (0.90 == 90%)."""
    raw = getattr(settings, "MINING", {}).get("MAX_CAPACITY_UTILISATION", 0.9)
    ceiling = Decimal(str(raw))
    if ceiling > 1:  # someone configured 90 instead of 0.90
        ceiling /= Decimal(100)
    return ceiling


def _default_sim_state(rig: MiningRig, now) -> dict:
    """Initialise sim state from rig nameplate specs, preserving any state
    persisted by the previous tick (including ``last_sim_at`` so the next tick
    can measure its real dt, and the share accumulator / sim clock)."""
    saved = rig.sim_state or {}
    board_temps = list(saved.get("board_temps") or [])
    board_temps = (board_temps + [AMBIENT_DEFAULT_C] * 3)[:3]
    state = {
        "board_temp_c": AMBIENT_DEFAULT_C,
        "board_temps": board_temps,
        "exhaust_temp_c": AMBIENT_DEFAULT_C,
        "fan_fraction": 0.0,
        "hashrate_ths": 0.0,
        "power_w": 0.0,
        "energy_kwh": 0.0,
        "uptime_seconds": 0.0,
        "ambient_temp_c": AMBIENT_DEFAULT_C,
        "sim_time": 0.0,
        "share_accumulator": 0.0,
        "last_sim_at": None,
    }
    for key in state:
        if key in saved:
            state[key] = saved[key]
    # Normalise numeric fields that are integral to the physics.
    state["board_temp_c"] = float(state["board_temp_c"])
    state["exhaust_temp_c"] = float(state["exhaust_temp_c"])
    state["fan_fraction"] = float(state["fan_fraction"])
    state["hashrate_ths"] = float(state["hashrate_ths"])
    state["power_w"] = float(state["power_w"])
    state["energy_kwh"] = float(state["energy_kwh"])
    state["uptime_seconds"] = float(state["uptime_seconds"])
    state["ambient_temp_c"] = float(state["ambient_temp_c"])
    state["sim_time"] = float(state["sim_time"])
    state["share_accumulator"] = float(state["share_accumulator"])
    state["board_temps"] = [float(t) for t in state["board_temps"]]
    return state


def _fan_target(rig: MiningRig, temp_c: float, is_on: bool) -> float:
    """Compute target fan fraction (0-1) for the current conditions."""
    if rig.fan_mode == "max":
        return 1.0
    if rig.fan_mode == "manual":
        return rig.manual_fan_pct / 100.0
    # Auto curve.
    if is_on:
        return max(0.25, min(1.0, 0.28 + (temp_c - 45.0) / 42.0))
    return max(0.0, min(0.35, (temp_c - 34.0) / 35.0))


def _simulate_rig(rig: MiningRig, state: dict, now, dt_seconds: float) -> dict:
    """Run one physics tick for a single rig and return updated state + telemetry values.

    ``dt_seconds`` is wall-clock elapsed since the last tick, so the simulation
    remains time-accurate regardless of beat interval or worker delay.
    """
    mode = MODES.get(rig.operating_mode, MODES["normal"])
    # A faulted rig still hashes (degraded board health / extra heat), matching
    # the X9 simulator: faults derate output, they do not stop the machine.
    # Only OFFLINE / MAINTENANCE / RETIRED rigs are actually off.
    is_on = rig.status in (RigStatus.ONLINE, RigStatus.DEGRADED)
    is_mining = is_on

    # --- Power target -------------------------------------------------------
    load = 1.0 if is_mining else 0.0
    nominal_w = float(rig.power_draw_w)
    power_target = (
        nominal_w
        * mode["power"]
        * load
        * (rig.sim_state.get("voltage_factor", 1.0) ** 2)  # placeholder for future voltage control
        * rig.sim_state.get("freq_factor", 1.0)            # placeholder for future frequency control
        * 1.0  # power limit placeholder (100%)
    )
    power_target = min(power_target, nominal_w * 1.5)
    if not is_on:
        power_target = 0.0

    # --- Heat / cooling -----------------------------------------------------
    ambient = state["ambient_temp_c"]
    heat_input = load * 46.0 * mode["heat"]  # X9: load * 46 * mode.heat * freq * volt
    fan = state["fan_fraction"]
    cooling = (0.30 + fan * 0.85)
    base = ambient + heat_input * (1.02 - 0.37 * cooling)

    # Temperature approaches base exponentially.
    current_temp = state["board_temp_c"]
    new_temp = current_temp + (base - current_temp) * min(1.0, dt_seconds * TEMP_APPROACH_RATE)

    # Fan approaches target exponentially.
    target_fan = _fan_target(rig, new_temp, is_on)
    new_fan = fan + (target_fan - fan) * min(1.0, dt_seconds * FAN_APPROACH_RATE)

    # --- Per-board temperatures --------------------------------------------
    sim_time = state.get("sim_time", 0.0) + dt_seconds
    board_temps = []
    for i in range(3):
        ripple = math.sin(sim_time * (0.7 + i * 0.15)) * 0.6 if is_mining else 0.0
        fault_bonus = FAULT_TEMP_BONUS_C if (rig.fault_state in ("thermal", "board") and rig.fault_board == i) else 0.0
        local = base + BOARD_OFFSETS_C[i] + ripple + fault_bonus
        prev_board = state["board_temps"][i] if i < len(state["board_temps"]) else current_temp
        approach = min(1.0, dt_seconds * (0.18 + i * 0.008))
        board_temps.append(prev_board + (local - prev_board) * approach)
    avg_board_temp = sum(board_temps) / len(board_temps)

    # Exhaust temperature.
    exhaust_prev = state["exhaust_temp_c"]
    exhaust_target = ambient + max(0.0, new_temp - ambient) * (0.48 + new_fan * 0.22)
    new_exhaust = exhaust_prev + (exhaust_target - exhaust_prev) * min(1.0, dt_seconds * 0.25)

    # --- Hashrate with thermal derating ------------------------------------
    derate = max(MIN_DERATE, min(1.0, 1.0 - max(0.0, new_temp - DERATE_THRESHOLD_C) * DERATE_SLOPE))
    board_health = BOARD_HEALTH_FAULT if rig.fault_state in ("performance", "board") else BOARD_HEALTH_NORMAL
    nominal_ths = float(rig.nominal_hashrate_ths)
    hash_target = (
        nominal_ths
        * mode["hash"]
        * derate
        * board_health
    )
    if not is_mining:
        hash_target = 0.0
    current_hash = state["hashrate_ths"]
    new_hash = current_hash + (hash_target - current_hash) * min(1.0, dt_seconds * HASHRATE_APPROACH_RATE)

    # --- Power approaches target ------------------------------------------
    current_power = state["power_w"]
    new_power = current_power + (power_target - current_power) * min(1.0, dt_seconds * POWER_APPROACH_RATE)

    # --- Energy accumulates -------------------------------------------------
    new_energy = state["energy_kwh"] + new_power * dt_seconds / 3_600_000.0

    # --- Uptime -------------------------------------------------------------
    new_uptime = state["uptime_seconds"] + (dt_seconds if is_mining else 0.0)

    # --- Shares -------------------------------------------------------------
    accepted = 0
    rejected = 0
    share_accumulator = float(state.get("share_accumulator", 0.0))
    if is_mining:
        share_rate = new_hash * SHARE_RATE_PER_TH
        share_accumulator += share_rate * dt_seconds
        while share_accumulator >= 1.0:
            share_accumulator -= 1.0
            if random.random() < ACCEPT_PROBABILITY:
                accepted += 1
            else:
                rejected += 1

    # --- Rare block event ---------------------------------------------------
    block_event = False
    if is_mining and random.random() < dt_seconds * new_hash * BLOCK_EVENT_PROBABILITY_PER_TH_PER_S:
        block_event = True

    # --- Direct coin mining -------------------------------------------------
    # coin_mined = (rig_hashrate / network_hashrate) * block_reward * seconds / block_time
    coin_mined = ZERO
    if is_mining and new_hash > 0:
        difficulty_row = (
            NetworkDifficulty.objects.filter(algorithm=rig.algorithm)
            .order_by("-captured_at")
            .first()
        )
        if difficulty_row and difficulty_row.network_hashrate_ths > 0 and difficulty_row.block_reward > 0:
            share_of_network = Decimal(str(new_hash)) / Decimal(difficulty_row.network_hashrate_ths)
            coin_per_second = (
                Decimal(difficulty_row.block_reward) / Decimal(difficulty_row.block_time_seconds)
            )
            coin_mined = (share_of_network * coin_per_second * dt_seconds).quantize(
                Decimal("0." + "0" * 18)
            )

    # --- Thermal shutdown ---------------------------------------------------
    shutdown = False
    if is_on and (new_temp >= rig.temp_limit_c or any(t >= rig.temp_limit_c + 4 for t in board_temps)):
        shutdown = True
        is_on = False
        is_mining = False

    # --- Rig status transitions ---------------------------------------------
    new_status = rig.status
    if shutdown:
        new_status = RigStatus.OFFLINE
    elif is_on and rig.fault_state != "none":
        new_status = RigStatus.DEGRADED  # online but faulted / underperforming
    elif new_temp > 80.0:
        new_status = RigStatus.DEGRADED  # thermal throttling
    elif is_on:
        new_status = RigStatus.ONLINE

    state.update({
        "board_temp_c": round(avg_board_temp, 2),
        "board_temps": [round(t, 2) for t in board_temps],
        "exhaust_temp_c": round(new_exhaust, 2),
        "fan_fraction": round(new_fan, 4),
        "hashrate_ths": round(new_hash, 4),
        "power_w": round(new_power, 2),
        "energy_kwh": round(new_energy, 4),
        "uptime_seconds": round(new_uptime, 2),
        "sim_time": round(sim_time, 2),
        "share_accumulator": round(share_accumulator, 6),
        "last_sim_at": now.isoformat(),
        "ambient_temp_c": round(ambient, 1),
    })

    telemetry = {
        "hashrate_ths": Decimal(str(round(new_hash, 6))),
        "accepted_shares": accepted,
        "rejected_shares": rejected,
        "stale_shares": 0,
        "temp_board_c": round(avg_board_temp, 2),
        "temp_chip_c": round(avg_board_temp + 5.0, 2),  # chips run hotter than boards
        "power_actual_w": Decimal(str(round(new_power, 2))),
        "fan_rpm": int(round(new_fan * FAN_MAX_RPM)),
        "uptime_seconds": int(round(new_uptime)),
        "coin_mined": coin_mined,
        "is_mining": is_mining,
        "source": "simulator",
        "raw_payload": {
            "mode": rig.operating_mode,
            "fan_mode": rig.fan_mode,
            "temp_limit_c": rig.temp_limit_c,
            "board_temps": [round(t, 2) for t in board_temps],
            "exhaust_temp_c": round(new_exhaust, 2),
            "derate": round(derate, 4),
            "board_health": board_health,
            "block_event": block_event,
            "thermal_shutdown": shutdown,
            "coin_mined": str(coin_mined),
        },
    }

    return state, telemetry, new_status, shutdown


@shared_task(name="apps.fleet.tasks.collect_rig_telemetry")
def collect_rig_telemetry(since: str | None = None, until: str | None = None) -> dict:
    """Denormalise the newest real telemetry sample onto each active rig.

    No sample is fabricated: when a rig has no telemetry in the window it is
    reported as stale and its stored value is left untouched. Running the task
    twice is harmless - a second run sees its own updates and changes nothing.
    """
    since_dt = _parse_dt(since)
    until_dt = _parse_dt(until)

    samples = RigTelemetry.objects.all()
    if since_dt:
        samples = samples.filter(recorded_at__gte=since_dt)
    if until_dt:
        samples = samples.filter(recorded_at__lte=until_dt)

    latest: dict = {}
    for sample in samples.select_related("rig").order_by("recorded_at", "pk").iterator():
        latest[sample.rig_id] = sample

    updated = 0
    unchanged = 0
    stale_rig_ids: list[str] = []
    with transaction.atomic():
        rigs = MiningRig.objects.exclude(status=RigStatus.RETIRED).select_for_update()
        for rig in rigs:
            sample = latest.get(rig.pk)
            if sample is None:
                stale_rig_ids.append(str(rig.pk))
                logger.warning("rig_telemetry_stale rig=%s", rig.pk)
                continue
            if Decimal(rig.measured_hashrate_ths) != Decimal(sample.hashrate_ths):
                MiningRig.objects.filter(pk=rig.pk).update(measured_hashrate_ths=sample.hashrate_ths)
                updated += 1
            else:
                unchanged += 1

    if stale_rig_ids:
        logger.warning("fleet_telemetry_incomplete stale=%s updated=%s", len(stale_rig_ids), updated)
    return {
        "updated": updated,
        "unchanged": unchanged,
        "stale": len(stale_rig_ids),
        "stale_rig_ids": stale_rig_ids,
        "since": since_dt.isoformat() if since_dt else None,
        "until": until_dt.isoformat() if until_dt else None,
    }


@shared_task(name="apps.fleet.tasks.simulate_rig")
def simulate_rig(rig_id: str | None = None, tick_seconds: int = 30) -> dict:
    """Run one physics tick for one rig, or all ONLINE/DEGRADED rigs.

    Writes a ``RigTelemetry`` row per rig and persists updated ``sim_state`` on
    the rig. Safe to repeat: each call resumes from the last sim_state and uses
    wall-clock elapsed time as dt.

    Args:
        rig_id: Optional UUID of a single rig to simulate. If None, simulates
                all rigs with status ONLINE or DEGRADED.
        tick_seconds: Expected tick interval (used for logging only; dt is
                      measured from wall clock).
    """
    now = timezone.now()
    rigs_qs = MiningRig.objects.exclude(status=RigStatus.RETIRED)
    if rig_id:
        rigs_qs = rigs_qs.filter(pk=rig_id)
    else:
        # DEGRADED rigs must keep ticking too: they are still hashing, and
        # excluding them would strand a throttled rig in that state forever.
        rigs_qs = rigs_qs.filter(status__in=(RigStatus.ONLINE, RigStatus.DEGRADED))

    # Real collectors take precedence for both scheduled and explicitly
    # targeted runs. Previously the rig_id path bypassed this guard, allowing
    # an operator-triggered simulation to write synthetic telemetry over a
    # rig that was actively reporting from its collector.
    recent_real_since = now - timedelta(minutes=15)
    candidate_ids = set(rigs_qs.values_list("pk", flat=True))
    recent_real_rig_ids = set(
        RigTelemetry.objects.filter(
            rig_id__in=candidate_ids,
            source__in=("rig_agent", "rig_http"),
            recorded_at__gte=recent_real_since,
        ).values_list("rig_id", flat=True)
    )
    skipped_real = len(recent_real_rig_ids)
    if recent_real_rig_ids:
        rigs_qs = rigs_qs.exclude(pk__in=recent_real_rig_ids)

    rigs = list(rigs_qs.select_related("facility"))
    simulated = 0
    skipped = 0
    shutdowns = 0

    with transaction.atomic():
        for rig in rigs:
            # Lock the rig row for update so concurrent sim tasks don't race.
            rig = MiningRig.objects.select_for_update().get(pk=rig.pk)

            # Re-check after taking the row lock. A real collector may have
            # reported after the initial candidate query.
            if RigTelemetry.objects.filter(
                rig=rig,
                source__in=("rig_agent", "rig_http"),
                recorded_at__gte=recent_real_since,
            ).exists():
                skipped_real += 1
                continue

            state = _default_sim_state(rig, now)

            # Compute dt from last simulation tick.
            last_sim_at = None
            if state.get("last_sim_at"):
                last_sim_at = parse_datetime(state["last_sim_at"])
                if last_sim_at and timezone.is_naive(last_sim_at):
                    last_sim_at = timezone.make_aware(last_sim_at)

            if last_sim_at is None:
                # First ever tick: initialise state without advancing physics.
                dt_seconds = 0.0
            else:
                dt_seconds = (now - last_sim_at).total_seconds()
                # Cap dt so a worker outage doesn't simulate hours in one tick.
                dt_seconds = min(dt_seconds, 300.0)

            try:
                new_state, telemetry, new_status, shutdown = _simulate_rig(rig, state, now, dt_seconds)
            except Exception:
                logger.exception("simulate_rig_failed rig=%s", rig.pk)
                skipped += 1
                continue

            # Persist telemetry row.
            RigTelemetry.objects.create(
                rig=rig,
                recorded_at=now,
                hashrate_ths=telemetry["hashrate_ths"],
                accepted_shares=telemetry["accepted_shares"],
                rejected_shares=telemetry["rejected_shares"],
                stale_shares=telemetry["stale_shares"],
                temp_board_c=telemetry["temp_board_c"],
                temp_chip_c=telemetry["temp_chip_c"],
                power_actual_w=telemetry["power_actual_w"],
                fan_rpm=telemetry["fan_rpm"],
                uptime_seconds=telemetry["uptime_seconds"],
                is_mining=telemetry["is_mining"],
                source="simulator",
                raw_payload=telemetry["raw_payload"],
            )

            # Update rig denormalised fields and sim state.
            update_fields = ["sim_state", "updated_at"]
            if rig.measured_hashrate_ths != telemetry["hashrate_ths"]:
                rig.measured_hashrate_ths = telemetry["hashrate_ths"]
                update_fields.append("measured_hashrate_ths")
            if new_status != rig.status:
                rig.status = new_status
                update_fields.append("status")
            rig.sim_state = new_state
            rig.save(update_fields=update_fields)

            simulated += 1
            if shutdown:
                shutdowns += 1
                logger.warning("rig_thermal_shutdown rig=%s temp=%.1fC limit=%dC", rig.pk, new_state["board_temp_c"], rig.temp_limit_c)

    return {
        "simulated": simulated,
        "skipped": skipped,
        "skipped_real": skipped_real,
        "shutdowns": shutdowns,
        "tick_seconds": tick_seconds,
        "ran_at": now.isoformat(),
    }


@shared_task(name="apps.fleet.tasks.ingest_pool_payouts")
def ingest_pool_payouts() -> dict:
    """Poll every pull-provider pool once and record any new payouts.

    Webhook/manual pools are push-only and skipped here. Each pool stamps
    its own last_ingest_* status in apps.fleet.ingest, so one broken pool
    API cannot block the others. New rows are picked up by the accrual
    post_pool_payouts task on its next run.
    """
    pools = list(
        MiningPool.objects.filter(is_active=True).exclude(
            ingest_provider__in=("manual", "webhook")
        )
    )
    results = []
    for pool in pools:
        try:
            results.append(_ingest_pool(pool))
        except Exception:  # noqa: BLE001 - ingest_pool stamps status itself; belt and braces
            logger.exception("pool_ingest_task_failed pool=%s", pool.pk)
            results.append({"pool_id": str(pool.pk), "provider": pool.ingest_provider, "error": "task failure"})
    return {
        "pools_checked": len(pools),
        "created": sum(r.get("created", 0) for r in results),
        "duplicates": sum(r.get("duplicates", 0) for r in results),
        "results": results,
    }


@shared_task(name="apps.fleet.tasks.poll_rig_collectors")
def poll_rig_collectors() -> dict:
    """Poll collector_url on every rig that has one configured.

    Push-agent rigs (telemetry_secret only) write their own rows via the
    ingest endpoint and are untouched here. Failures stamp
    last_collector_error on the rig and are logged, never raised.
    """
    rigs = list(
        MiningRig.objects.exclude(status=RigStatus.RETIRED)
        .exclude(collector_url="")
        .order_by("facility__code", "name")
    )
    polled = failed = 0
    for rig in rigs:
        try:
            _poll_rig_collector(rig)
            polled += 1
        except Exception:  # noqa: BLE001 - per-rig isolation, status stamped by poll
            failed += 1
            logger.warning("rig_collector_poll_failed rig=%s", rig.pk)
    return {"polled": polled, "failed": failed, "rigs": len(rigs)}


@shared_task(name="apps.fleet.tasks.snapshot_fleet_hashrate")
def snapshot_fleet_hashrate(captured_at: str | None = None) -> dict:
    """Record total/sold/unsold hashrate per algorithm for one period.

    ``captured_at`` defaults to the current hour, so beat redeliveries within an
    hour update the same snapshot instead of creating a new one. Rigs contribute
    capacity; virtual miners (at ``effective_hashrate_ths``, which already
    includes upgrades) contribute sold capacity. A shortfall is logged loudly,
    because selling more hashrate than the fleet has is the failure mode this
    snapshot exists to prevent.
    """
    from apps.miners.models import VirtualMiner

    period = _parse_dt(captured_at) or timezone.now().replace(minute=0, second=0, microsecond=0)
    ceiling = _capacity_ceiling()
    uptime_since = period - timedelta(hours=24)

    rigs = list(MiningRig.objects.exclude(status=RigStatus.RETIRED).select_related("facility"))
    from_rigs = {rig.algorithm for rig in rigs}
    sold_by_algorithm: dict[str, Decimal] = {}
    for algorithm, hashrate in (
        VirtualMiner.objects.exclude(status__in=TERMINAL_MINER_STATUSES)
        .values_list("algorithm", "effective_hashrate_ths")
    ):
        sold_by_algorithm[algorithm] = sold_by_algorithm.get(algorithm, ZERO) + Decimal(hashrate)

    algorithms = sorted(from_rigs | set(sold_by_algorithm))
    over_capacity: list[str] = []

    with transaction.atomic():
        for algorithm in algorithms:
            alg_rigs = [rig for rig in rigs if rig.algorithm == algorithm]
            nominal = sum((Decimal(rig.nominal_hashrate_ths) for rig in alg_rigs), ZERO)
            measured = sum((Decimal(rig.measured_hashrate_ths) for rig in alg_rigs), ZERO)
            sellable = sum(
                (Decimal(rig.sellable_hashrate_ths) for rig in alg_rigs if rig.is_sellable), ZERO
            )
            sold = sold_by_algorithm.get(algorithm, ZERO)
            unsold = max(sellable - sold, ZERO)
            utilisation = (sold / sellable * 100).quantize(Decimal("0.001")) if sellable > 0 else ZERO

            stats = RigTelemetry.objects.filter(
                rig_id__in=[rig.pk for rig in alg_rigs], recorded_at__gte=uptime_since, recorded_at__lte=period
            ).aggregate(total=Count("id"), mining=Count("id", filter=Q(is_mining=True)))
            uptime = (
                (Decimal(stats["mining"]) / Decimal(stats["total"]) * 100).quantize(Decimal("0.001"))
                if stats["total"]
                else ZERO
            )

            is_over = bool(sold > sellable * ceiling)
            if is_over:
                over_capacity.append(algorithm)
                logger.warning(
                    "fleet_over_capacity algorithm=%s sold=%s sellable=%s ceiling=%s",
                    algorithm, sold, sellable, ceiling,
                )

            FleetCapacitySnapshot.objects.update_or_create(
                algorithm=algorithm,
                captured_at=period,
                defaults={
                    "total_nominal_ths": nominal,
                    "total_measured_ths": measured,
                    "sellable_ths": sellable,
                    "sold_ths": sold,
                    "unsold_ths": unsold,
                    "rigs_total": len(alg_rigs),
                    "rigs_online": sum(rig.status == RigStatus.ONLINE for rig in alg_rigs),
                    "rigs_degraded": sum(rig.status == RigStatus.DEGRADED for rig in alg_rigs),
                    "rigs_offline": sum(rig.status == RigStatus.OFFLINE for rig in alg_rigs),
                    "utilisation_pct": utilisation,
                    "fleet_uptime_pct": uptime,
                    "over_capacity_ceiling": is_over,
                },
            )

    return {
        "captured_at": period.isoformat(),
        "algorithms": algorithms,
        "snapshots": len(algorithms),
        "over_capacity": over_capacity,
    }


__all__ = [
    "collect_rig_telemetry",
    "ingest_pool_payouts",
    "poll_rig_collectors",
    "simulate_rig",
    "snapshot_fleet_hashrate",
]
