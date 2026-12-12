"""Physical fleet capacity reservation and activation.

Reservations are made before payment so concurrent orders cannot promise the
same TH/s. Only operational facilities and online, sellable rigs are eligible.
Legacy M2M links without allocation rows block a rig rather than being treated
as free capacity.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from apps.common.exceptions import DomainError
from apps.fleet.models import (
    FacilityStatus,
    MaintenanceWindow,
    MiningRig,
    RigStatus,
    RigTelemetry,
)
from apps.miners.models import (
    MinerRigAllocation,
    MinerRigAllocationStatus,
    VirtualMiner,
    VirtualMinerStatus,
)


class PhysicalCapacityError(DomainError):
    code = "capacity_exhausted"
    status_code = 409
    default_message = "No eligible physical mining capacity is available."


def _rig_in_maintenance(rig: MiningRig, now) -> bool:
    return MaintenanceWindow.objects.filter(
        Q(rig_id=rig.pk) | Q(facility_id=rig.facility_id),
        started_at__lte=now,
    ).filter(Q(ended_at__isnull=True) | Q(ended_at__gt=now)).exists()


def _fresh_real_hashrate(rig: MiningRig, now) -> Decimal | None:
    """Return recent collector-measured hashrate; simulator samples never qualify."""
    sample = RigTelemetry.objects.filter(
        rig=rig,
        source__in=("rig_agent", "rig_http"),
        recorded_at__gte=now - timedelta(minutes=15),
        recorded_at__lte=now,
        is_mining=True,
        hashrate_ths__gt=0,
    ).order_by("-recorded_at").first()
    return Decimal(sample.hashrate_ths) if sample else None


def _has_unreconciled_legacy_miners() -> bool:
    """Block new sales until every active legacy contract has complete backing."""
    return VirtualMiner.objects.filter(
        status__in=(
            VirtualMinerStatus.ACTIVE,
            VirtualMinerStatus.PAUSED,
            VirtualMinerStatus.SUSPENDED,
        ),
        is_sandbox=False,
    ).annotate(
        active_allocated_hashrate=Sum(
            "rig_allocations__reserved_hashrate_ths",
            filter=Q(rig_allocations__status=MinerRigAllocationStatus.ACTIVE),
        )
    ).filter(
        Q(active_allocated_hashrate__isnull=True)
        | Q(active_allocated_hashrate__lt=F("effective_hashrate_ths"))
    ).exists()


def _has_unreconciled_legacy_claim(rig: MiningRig, *, exclude_miner_id=None) -> bool:
    """Fail closed on another active legacy M2M claim without a matching allocation."""
    claims = rig.allocated_miners.filter(
        status__in=(
            VirtualMinerStatus.ACTIVE,
            VirtualMinerStatus.PAUSED,
            VirtualMinerStatus.SUSPENDED,
        ),
        is_sandbox=False,
    )
    if exclude_miner_id is not None:
        claims = claims.exclude(pk=exclude_miner_id)
    return claims.exclude(
        rig_allocations__rig=rig,
        rig_allocations__status=MinerRigAllocationStatus.ACTIVE,
    ).exists()


def physical_rig_capacity_snapshot(rig: MiningRig, *, now=None, exclude_miner_id=None) -> dict | None:
    """Return capacity evidence for a rig only when it is currently sale-eligible."""
    now = now or timezone.now()
    real_hashrate = _fresh_real_hashrate(rig, now)
    if (
        real_hashrate is None
        or rig.status != RigStatus.ONLINE
        or not rig.is_sellable
        or Decimal(rig.sellable_hashrate_ths) <= 0
        or rig.retired_at is not None
        or rig.facility.status != FacilityStatus.OPERATIONAL
        or _rig_in_maintenance(rig, now)
        or _has_unreconciled_legacy_claim(rig, exclude_miner_id=exclude_miner_id)
    ):
        return None
    committed = MinerRigAllocation.objects.filter(
        rig=rig,
        status__in=(MinerRigAllocationStatus.RESERVED, MinerRigAllocationStatus.ACTIVE),
    ).aggregate(total=Sum("reserved_hashrate_ths"))["total"] or Decimal("0")
    sellable_now = min(Decimal(rig.sellable_hashrate_ths), real_hashrate)
    available = max(Decimal("0"), sellable_now - Decimal(committed))
    return {
        "fresh_real_hashrate_ths": real_hashrate,
        "sellable_hashrate_ths": sellable_now,
        "committed_hashrate_ths": Decimal(committed),
        "available_hashrate_ths": available,
    }


@transaction.atomic
def reconcile_legacy_miner_backing(
    miner_id,
    requested_allocations: list[dict],
    *,
    reason: str,
) -> tuple[list[MinerRigAllocation], list[MinerRigAllocation]]:
    """Replace a legacy miner's physical mapping with an exact, verified assignment.

    Existing claims belonging to this miner are credited back when checking a
    replacement. Other customers' reservations remain fully committed. Old
    claims are released and the replacement is written atomically.
    """
    now = timezone.now()
    miner = (
        VirtualMiner.objects.select_for_update()
        .select_related("user", "sku", "reward_asset")
        .filter(pk=miner_id)
        .first()
    )
    if miner is None:
        raise VirtualMiner.DoesNotExist
    if miner.is_sandbox or miner.status not in (
        VirtualMinerStatus.ACTIVE,
        VirtualMinerStatus.PAUSED,
        VirtualMinerStatus.SUSPENDED,
    ):
        raise PhysicalCapacityError("Only existing real customer contracts can be reconciled.")
    if miner.expires_at is not None and miner.expires_at <= now:
        raise PhysicalCapacityError("An expired customer contract cannot be assigned physical capacity.")

    pending_rows = MinerRigAllocation.objects.filter(
        miner=miner,
        status=MinerRigAllocationStatus.RESERVED,
    )
    if pending_rows.exists():
        raise PhysicalCapacityError(
            "This contract has a pending allocation reservation. Resolve its source order before reconciliation."
        )

    previous_active = list(
        MinerRigAllocation.objects.select_for_update()
        .filter(miner=miner, status=MinerRigAllocationStatus.ACTIVE)
        .order_by("rig_id", "pk")
    )
    required = Decimal(miner.effective_hashrate_ths)
    if required <= 0:
        raise PhysicalCapacityError("The miner has no positive contracted hashrate to back.")
    if not requested_allocations:
        raise PhysicalCapacityError("Select at least one physical rig allocation.")

    normalized: list[tuple[str, Decimal]] = []
    seen_rigs: set[str] = set()
    total = Decimal("0")
    for item in requested_allocations:
        rig_id = str(item["rig_id"])
        amount = Decimal(item["hashrate_ths"])
        if rig_id in seen_rigs:
            raise PhysicalCapacityError("Each physical rig can appear only once in a reconciliation.")
        if amount <= 0:
            raise PhysicalCapacityError("Every rig allocation must be greater than zero.")
        seen_rigs.add(rig_id)
        normalized.append((rig_id, amount))
        total += amount

    if total != required:
        raise PhysicalCapacityError(
            "The physical allocations must exactly equal the miner's contracted hashrate.",
            details={"required_hashrate_ths": str(required), "submitted_hashrate_ths": str(total)},
        )

    previous_by_rig: dict[str, Decimal] = {}
    for allocation in previous_active:
        rig_key = str(allocation.rig_id)
        previous_by_rig[rig_key] = previous_by_rig.get(rig_key, Decimal("0")) + Decimal(
            allocation.reserved_hashrate_ths
        )

    # M2M-only legacy links have no authoritative allocation row. They are
    # exposed to staff as conservative full-contract claims, but are not added
    # back here because snapshot() never subtracted them from capacity totals.
    linked_rig_ids = set(str(value) for value in miner.allocated_rigs.values_list("pk", flat=True))

    lock_ids = seen_rigs | set(previous_by_rig) | linked_rig_ids
    rigs = list(
        MiningRig.objects.select_for_update()
        .select_related("facility")
        .filter(pk__in=lock_ids)
        .order_by("pk")
    )
    rigs_by_id = {str(rig.pk): rig for rig in rigs}
    if len(rigs_by_id) != len(lock_ids):
        raise PhysicalCapacityError("One or more currently assigned or selected physical rigs no longer exist.")

    for rig_id, amount in normalized:
        rig = rigs_by_id[rig_id]
        if rig.algorithm.casefold() != miner.algorithm.casefold():
            raise PhysicalCapacityError(
                f"Rig {rig.name} uses {rig.algorithm}, which does not match this miner's {miner.algorithm} contract."
            )
        snapshot = physical_rig_capacity_snapshot(
            rig,
            now=now,
            exclude_miner_id=miner.pk,
        )
        if snapshot is None:
            raise PhysicalCapacityError(
                f"Rig {rig.name} is not eligible: it must be online, in an operational facility, outside maintenance, and reporting fresh real collector telemetry."
            )
        available_to_this_contract = max(
            Decimal("0"),
            snapshot["sellable_hashrate_ths"]
            - snapshot["committed_hashrate_ths"]
            + previous_by_rig.get(rig_id, Decimal("0")),
        )
        if amount > available_to_this_contract:
            raise PhysicalCapacityError(
                f"Rig {rig.name} does not have enough uncommitted measured capacity after accounting for this contract's existing claim.",
                details={
                    "rig_id": rig_id,
                    "requested_hashrate_ths": str(amount),
                    "available_hashrate_ths": str(available_to_this_contract),
                },
            )

    for allocation in previous_active:
        allocation.status = MinerRigAllocationStatus.RELEASED
        allocation.released_at = now
        allocation.release_reason = f"Replaced by cpanel reconciliation: {reason}"[:255]
        allocation.save(
            update_fields=["status", "released_at", "release_reason", "updated_at"]
        )

    created: list[MinerRigAllocation] = []
    for rig_id, amount in normalized:
        rig = rigs_by_id[rig_id]
        created.append(MinerRigAllocation.objects.create(
            order=None,
            rig=rig,
            miner=miner,
            unit_index=0,
            reserved_hashrate_ths=amount,
            status=MinerRigAllocationStatus.ACTIVE,
            reserved_until=miner.expires_at or now,
            activated_at=now,
        ))
    miner.allocated_rigs.set([rigs_by_id[rig_id] for rig_id, _amount in normalized])
    return created, previous_active


def available_hashrate_for_sku(sku) -> Decimal:
    """Read-only display estimate of uncommitted eligible fleet capacity.

    Checkout still re-locks rigs and creates reservations; this value is not a
    promise and may change between catalogue display and order submission.
    """
    now = timezone.now()
    if _has_unreconciled_legacy_miners():
        return Decimal("0")
    rigs = MiningRig.objects.select_related("facility").filter(
        algorithm=sku.algorithm,
        status=RigStatus.ONLINE,
        is_sellable=True,
        sellable_hashrate_ths__gt=0,
        facility__status=FacilityStatus.OPERATIONAL,
        retired_at__isnull=True,
    )
    available = Decimal("0")
    for rig in rigs.iterator():
        real_hashrate = _fresh_real_hashrate(rig, now)
        if (
            real_hashrate is None
            or _rig_in_maintenance(rig, now)
            or _has_unreconciled_legacy_claim(rig)
        ):
            continue
        committed = MinerRigAllocation.objects.filter(
            rig=rig,
            status__in=(MinerRigAllocationStatus.RESERVED, MinerRigAllocationStatus.ACTIVE),
        ).aggregate(total=Sum("reserved_hashrate_ths"))["total"] or Decimal("0")
        available += max(Decimal("0"), min(Decimal(rig.sellable_hashrate_ths), real_hashrate) - Decimal(committed))
    return available


@transaction.atomic
def reserve_order_capacity(order, sku) -> list[MinerRigAllocation]:
    """Reserve each rental unit's hashrate across eligible physical rigs."""
    now = timezone.now()
    if _has_unreconciled_legacy_miners():
        raise PhysicalCapacityError(
            "Existing active contracts need physical backing reconciliation before new sales."
        )
    required_per_unit = Decimal(sku.base_hashrate_ths)
    if required_per_unit <= 0:
        raise PhysicalCapacityError("The SKU has no positive contracted hashrate.")

    rigs = list(
        MiningRig.objects.select_for_update()
        .select_related("facility")
        .filter(
            algorithm=sku.algorithm,
            status=RigStatus.ONLINE,
            is_sellable=True,
            sellable_hashrate_ths__gt=0,
            facility__status=FacilityStatus.OPERATIONAL,
            retired_at__isnull=True,
        )
        .order_by("facility_id", "id")
    )

    remaining_by_rig: dict[str, Decimal] = {}
    for rig in rigs:
        real_hashrate = _fresh_real_hashrate(rig, now)
        if (
            real_hashrate is None
            or _rig_in_maintenance(rig, now)
            or _has_unreconciled_legacy_claim(rig)
        ):
            continue
        committed = MinerRigAllocation.objects.filter(
            rig=rig,
            status__in=(MinerRigAllocationStatus.RESERVED, MinerRigAllocationStatus.ACTIVE),
        ).aggregate(total=Sum("reserved_hashrate_ths"))["total"] or Decimal("0")
        available = min(Decimal(rig.sellable_hashrate_ths), real_hashrate) - Decimal(committed)
        if available > 0:
            remaining_by_rig[str(rig.pk)] = available

    created: list[MinerRigAllocation] = []
    for unit_index in range(order.quantity):
        needed = required_per_unit
        for rig in rigs:
            rig_key = str(rig.pk)
            available = remaining_by_rig.get(rig_key, Decimal("0"))
            if available <= 0:
                continue
            portion = min(available, needed)
            if portion <= 0:
                continue
            allocation = MinerRigAllocation.objects.create(
                order=order,
                rig=rig,
                unit_index=unit_index,
                reserved_hashrate_ths=portion,
                status=MinerRigAllocationStatus.RESERVED,
                reserved_until=order.expires_at,
            )
            created.append(allocation)
            remaining_by_rig[rig_key] = available - portion
            needed -= portion
            if needed <= 0:
                break
        if needed > 0:
            raise PhysicalCapacityError(
                "The physical fleet does not have enough uncommitted online capacity for this order.",
                details={"unit_index": unit_index, "unallocated_hashrate_ths": str(needed)},
            )
    return created


@transaction.atomic
def activate_order_allocations(order, miners: list[VirtualMiner]) -> None:
    """Convert reservations to active miner backing during fulfilment."""
    now = timezone.now()
    allocations = list(
        MinerRigAllocation.objects.select_for_update()
        .select_related("rig__facility")
        .filter(order=order, status=MinerRigAllocationStatus.RESERVED)
        .order_by("unit_index", "rig_id")
    )
    if len(miners) != order.quantity or not allocations:
        raise PhysicalCapacityError(
            "This order has no complete physical reservation. Reconcile it before fulfilment."
        )

    by_unit: dict[int, list[MinerRigAllocation]] = {}
    for allocation in allocations:
        rig = allocation.rig
        if (
            allocation.reserved_until <= now
            or rig.status != RigStatus.ONLINE
            or not rig.is_sellable
            or rig.facility.status != FacilityStatus.OPERATIONAL
            or _fresh_real_hashrate(rig, now) is None
            or _rig_in_maintenance(rig, now)
        ):
            raise PhysicalCapacityError(
                "A reserved rig is no longer eligible. Reassign capacity or refund the order before fulfilment."
            )
        by_unit.setdefault(allocation.unit_index, []).append(allocation)

    if set(by_unit) != set(range(order.quantity)):
        raise PhysicalCapacityError("The physical reservation is incomplete for one or more order units.")

    for unit_index, miner in enumerate(miners):
        unit_allocations = by_unit[unit_index]
        allocated = sum((Decimal(row.reserved_hashrate_ths) for row in unit_allocations), Decimal("0"))
        if allocated != Decimal(miner.effective_hashrate_ths):
            raise PhysicalCapacityError(
                "Reserved physical hashrate does not match the miner contract hashrate."
            )
        for allocation in unit_allocations:
            allocation.miner = miner
            allocation.status = MinerRigAllocationStatus.ACTIVE
            allocation.activated_at = now
            allocation.save(update_fields=["miner", "status", "activated_at", "updated_at"])
            miner.allocated_rigs.add(allocation.rig)


@transaction.atomic
def reserve_upgrade_capacity(order, miner: VirtualMiner, bonus_hashrate_ths: Decimal, quantity: int) -> list[MinerRigAllocation]:
    """Reserve the incremental hashrate snapshotted for a hardware upgrade."""
    required = Decimal(bonus_hashrate_ths) * int(quantity)
    if required == 0:
        return []
    if required < 0:
        raise PhysicalCapacityError("A hardware upgrade cannot reduce contracted hashrate.")

    now = timezone.now()
    if _has_unreconciled_legacy_miners():
        raise PhysicalCapacityError(
            "Existing active contracts need physical backing reconciliation before upgrade capacity can be sold."
        )
    rigs = list(
        MiningRig.objects.select_for_update()
        .select_related("facility")
        .filter(
            algorithm=miner.algorithm,
            status=RigStatus.ONLINE,
            is_sellable=True,
            sellable_hashrate_ths__gt=0,
            facility__status=FacilityStatus.OPERATIONAL,
            retired_at__isnull=True,
        )
        .order_by("facility_id", "id")
    )
    created: list[MinerRigAllocation] = []
    for rig in rigs:
        real_hashrate = _fresh_real_hashrate(rig, now)
        if (
            real_hashrate is None
            or _rig_in_maintenance(rig, now)
            or _has_unreconciled_legacy_claim(rig)
        ):
            continue
        committed = MinerRigAllocation.objects.filter(
            rig=rig,
            status__in=(MinerRigAllocationStatus.RESERVED, MinerRigAllocationStatus.ACTIVE),
        ).aggregate(total=Sum("reserved_hashrate_ths"))["total"] or Decimal("0")
        available = min(Decimal(rig.sellable_hashrate_ths), real_hashrate) - Decimal(committed)
        if available <= 0:
            continue
        portion = min(available, required)
        created.append(MinerRigAllocation.objects.create(
            order=order,
            rig=rig,
            unit_index=0,
            reserved_hashrate_ths=portion,
            status=MinerRigAllocationStatus.RESERVED,
            reserved_until=order.expires_at,
        ))
        required -= portion
        if required <= 0:
            break
    if required > 0:
        raise PhysicalCapacityError(
            "The physical fleet does not have enough uncommitted online capacity for this upgrade.",
            details={"unallocated_hashrate_ths": str(required)},
        )
    return created


@transaction.atomic
def activate_upgrade_allocations(order, miner: VirtualMiner, required_hashrate: Decimal) -> None:
    """Attach the upgrade's additional physical capacity to its existing miner."""
    required = Decimal(required_hashrate)
    if required == 0:
        return
    now = timezone.now()
    allocations = list(
        MinerRigAllocation.objects.select_for_update()
        .select_related("rig__facility")
        .filter(order=order, status=MinerRigAllocationStatus.RESERVED)
        .order_by("rig_id")
    )
    if not allocations or sum((Decimal(row.reserved_hashrate_ths) for row in allocations), Decimal("0")) != required:
        raise PhysicalCapacityError("This upgrade has no complete physical capacity reservation.")
    for allocation in allocations:
        rig = allocation.rig
        if (
            allocation.reserved_until <= now
            or rig.status != RigStatus.ONLINE
            or not rig.is_sellable
            or rig.facility.status != FacilityStatus.OPERATIONAL
            or _fresh_real_hashrate(rig, now) is None
            or _rig_in_maintenance(rig, now)
        ):
            raise PhysicalCapacityError(
                "A reserved rig is no longer eligible. Reassign capacity or refund the upgrade before fulfilment."
            )
        allocation.miner = miner
        allocation.status = MinerRigAllocationStatus.ACTIVE
        allocation.activated_at = now
        allocation.save(update_fields=["miner", "status", "activated_at", "updated_at"])
        miner.allocated_rigs.add(rig)


def miner_has_complete_physical_backing(miner: VirtualMiner) -> bool:
    """Check that every contracted TH/s is assigned to healthy physical rigs."""
    if miner.is_sandbox:
        return True
    allocations = list(
        MinerRigAllocation.objects.filter(
            miner=miner,
            status=MinerRigAllocationStatus.ACTIVE,
        ).select_related("rig__facility")
    )
    if not allocations:
        return False
    allocated = sum((Decimal(row.reserved_hashrate_ths) for row in allocations), Decimal("0"))
    if allocated < Decimal(miner.effective_hashrate_ths):
        return False
    allocation_rig_ids = {row.rig_id for row in allocations}
    linked_rig_ids = set(miner.allocated_rigs.values_list("id", flat=True))
    if allocation_rig_ids != linked_rig_ids:
        return False
    now = timezone.now()
    for allocation in allocations:
        rig = allocation.rig
        if (
            rig.status != RigStatus.ONLINE
            or not rig.is_sellable
            or rig.facility.status != FacilityStatus.OPERATIONAL
            or _fresh_real_hashrate(rig, now) is None
            or _rig_in_maintenance(rig, now)
        ):
            return False
    return True


@transaction.atomic
def release_order_reservations(order, *, reason: str = "order_cancelled") -> int:
    """Release only unactivated reservations; active contract backing is immutable here."""
    now = timezone.now()
    return MinerRigAllocation.objects.filter(
        order=order,
        status=MinerRigAllocationStatus.RESERVED,
    ).update(
        status=MinerRigAllocationStatus.RELEASED,
        released_at=now,
        release_reason=reason[:255],
        updated_at=now,
    )


@transaction.atomic
def release_miner_allocations(miner: VirtualMiner, *, reason: str = "contract_ended") -> int:
    """Release active physical capacity when a customer contract ends."""
    now = timezone.now()
    return MinerRigAllocation.objects.filter(
        miner=miner,
        status=MinerRigAllocationStatus.ACTIVE,
    ).update(
        status=MinerRigAllocationStatus.RELEASED,
        released_at=now,
        release_reason=reason[:255],
        updated_at=now,
    )
