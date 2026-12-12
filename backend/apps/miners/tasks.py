"""Scheduled virtual-miner lifecycle tasks."""
import logging

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from .allocations import release_miner_allocations
from .models import MinerEvent, MinerEventType, VirtualMiner, VirtualMinerStatus

logger = logging.getLogger("apps.miners.tasks")


@shared_task(name="apps.miners.tasks.expire_virtual_miners")
def expire_virtual_miners() -> dict:
    """Expire active miners whose term has ended, with an auditable event.

    Only ACTIVE miners are selected, so a redelivered run finds nothing to do.
    The event is appended in the same transaction as the status change: a
    miner's timeline must never disagree with its state after a partial failure.
    """
    now = timezone.now()
    expired_ids: list[str] = []
    with transaction.atomic():
        miners = VirtualMiner.objects.select_for_update().filter(
            status=VirtualMinerStatus.ACTIVE, expires_at__isnull=False, expires_at__lte=now
        )
        for miner in miners:
            expires_at = miner.expires_at
            miner.status = VirtualMinerStatus.EXPIRED
            miner.save(update_fields=["status", "updated_at"])
            release_miner_allocations(miner, reason="contract_expired")
            MinerEvent.objects.create(
                miner=miner,
                event_type=MinerEventType.EXPIRED,
                description=f"Rental term ended at {expires_at.isoformat()}.",
                data={
                    "expired_at": expires_at.isoformat(),
                    "previous_status": VirtualMinerStatus.ACTIVE,
                    "effective_hashrate_ths": str(miner.effective_hashrate_ths),
                },
            )
            expired_ids.append(str(miner.pk))

    if expired_ids:
        logger.warning("virtual_miners_expired count=%s", len(expired_ids))
    return {"expired": len(expired_ids), "miner_ids": expired_ids, "checked_at": now.isoformat()}


__all__ = ["expire_virtual_miners"]
