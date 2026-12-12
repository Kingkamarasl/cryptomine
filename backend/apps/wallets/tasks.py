"""Scheduled custody tasks referenced by ``config.celery.PROD_BEAT_SCHEDULE``."""

import logging

from celery import shared_task

from .fystack import FystackNotConfigured
from .reconciliation import (
    infer_swept_deposits,
    poll_pending_deposits,
    reconcile_custody_balances,
    reconcile_ledger_balances,
    run_reconciliation,
    sync_wallet_balances,
)

logger = logging.getLogger("apps.wallets.tasks")


@shared_task(name="apps.wallets.tasks.sync_wallet_balances")
def sync_wallet_balances_task() -> dict:
    """Sync provider balances and run ledger/custody reconciliation every five minutes."""

    try:
        return run_reconciliation()
    except FystackNotConfigured:
        logger.warning("wallet_balance_sync_skipped reason=fystack_not_configured")
        return {"skipped": "fystack_not_configured"}


@shared_task(name="apps.wallets.tasks.poll_pending_deposits")
def poll_pending_deposits_task(limit: int = 100) -> dict:
    """Credit confirmed deposits that missed or interrupted webhook processing."""

    return poll_pending_deposits(limit=limit)


@shared_task(name="apps.wallets.tasks.reconcile_custody_balances")
def reconcile_custody_balances_task() -> dict:
    return run_reconciliation()


@shared_task(name="apps.wallets.tasks.infer_swept_deposits")
def infer_swept_deposits_task() -> dict:
    return infer_swept_deposits()


__all__ = [
    "infer_swept_deposits",
    "infer_swept_deposits_task",
    "poll_pending_deposits",
    "poll_pending_deposits_task",
    "reconcile_custody_balances",
    "reconcile_custody_balances_task",
    "reconcile_ledger_balances",
    "run_reconciliation",
    "sync_wallet_balances",
    "sync_wallet_balances_task",
]
