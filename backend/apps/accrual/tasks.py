"""Scheduled reward-distribution tasks referenced by ``config.celery``.

Every task is safe to repeat: epoch opening is keyed on algorithm + window,
settlement is all-or-nothing with per-accrual ledger idempotency, and the two
derived read models are rebuilt with `update_or_create`.
"""

import logging

from celery import shared_task
from django.utils import timezone

from .models import AccrualEpoch, EpochStatus
from .services import (
    close_epoch,
    open_current_epochs,
    post_unreconciled_pool_payouts,
    rebuild_reward_projections,
)
from .services import (
    rebuild_earnings_summaries as rebuild_summary_rows,
)

logger = logging.getLogger("apps.accrual.tasks")


@shared_task(name="apps.accrual.tasks.close_current_epoch")
def close_current_epoch(limit: int = 10) -> dict:
    """Open the current windows and settle every epoch whose window has ended."""
    now = timezone.now()
    opened = open_current_epochs(moment=now)
    due = list(
        AccrualEpoch.objects.filter(
            period_end__lte=now,
            status__in=(EpochStatus.OPEN, EpochStatus.CLOSING, EpochStatus.FAILED),
        )
        .select_related("reward_asset")
        .order_by("period_end")[:limit]
    )
    results: list[dict] = []
    for epoch in due:
        try:
            results.append(close_epoch(epoch, triggered_by="scheduler"))
        except Exception as exc:
            logger.exception("close_epoch_task_failed epoch=%s", epoch.pk)
            results.append({"epoch_id": str(epoch.pk), "error": f"{type(exc).__name__}: {exc}"[:500]})
    return {
        "epochs_opened": len(opened),
        "epochs_due": len(due),
        "results": results,
    }


@shared_task(name="apps.accrual.tasks.post_pool_payouts")
def post_pool_payouts(limit: int = 100) -> dict:
    """Record real pool receipts in the ledger before settlement reads them."""
    result = post_unreconciled_pool_payouts(limit=limit)
    logger.info("pool_payouts_posted examined=%s posted=%s", result["examined"], result["posted"])
    return result


@shared_task(name="apps.accrual.tasks.rebuild_earnings_summaries")
def rebuild_earnings_summaries(days: int = 7) -> dict:
    """Refresh the pre-aggregated daily earnings used by the dashboard."""
    count = rebuild_summary_rows(days=days)
    logger.info("earnings_summaries_rebuilt days=%s rows=%s", days, count)
    return {"summaries": count, "days": days}


@shared_task(name="apps.accrual.tasks.compute_reward_projections")
def compute_reward_projections(sku_id=None, window: int = 7) -> dict:
    """Recompute the labelled estimates from realised, settled epochs."""
    count = rebuild_reward_projections(sku_id, window=window)
    logger.info("reward_projections_rebuilt rows=%s", count)
    return {"projections": count}


__all__ = [
    "close_current_epoch",
    "compute_reward_projections",
    "post_pool_payouts",
    "rebuild_earnings_summaries",
]
