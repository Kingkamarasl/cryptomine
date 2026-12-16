"""Scheduled order-housekeeping tasks.

Unpaid orders hold SKU inventory, so they must be released automatically rather
than waiting for a customer to come back and click cancel. The work goes through
``cancel_order`` so the cancellation follows the same rules as a customer-initiated
one (including capacity release and promotion reversal).
"""
import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Order, OrderStatus

logger = logging.getLogger("apps.orders.tasks")


@shared_task(name="apps.orders.tasks.cancel_stale_orders")
def cancel_stale_orders() -> dict:
    """Cancel AWAITING_PAYMENT orders older than ORDER_STALE_MINUTES."""
    from .services import cancel_order

    timeout_minutes = getattr(settings, "ORDER_STALE_MINUTES", 60)
    try:
        timeout = timedelta(minutes=float(timeout_minutes))
    except (TypeError, ValueError):
        logger.warning("stale_order_invalid_timeout value=%r using_default=60", timeout_minutes)
        timeout = timedelta(minutes=60)

    now = timezone.now()
    cutoff = now - timeout
    candidates = list(
        Order.objects.filter(status=OrderStatus.AWAITING_PAYMENT, created_at__lt=cutoff).values_list("pk", flat=True)
    )

    cancelled: list[str] = []
    failed: list[str] = []
    for order_id in candidates:
        try:
            with transaction.atomic():
                order = Order.objects.select_for_update().get(pk=order_id)
                cancel_order(order, order.user, reason="stale_unpaid")
        except Exception as exc:  # noqa: BLE001 - one bad order must not stall the sweep
            failed.append(str(order_id))
            logger.warning("stale_order_cancel_failed order=%s error=%s", order_id, exc)
        else:
            cancelled.append(str(order_id))

    if cancelled:
        logger.warning("stale_orders_cancelled count=%s", len(cancelled))
    return {
        "cancelled": len(cancelled),
        "failed": len(failed),
        "cancelled_order_ids": cancelled,
        "failed_order_ids": failed,
        "cutoff": cutoff.isoformat(),
    }


__all__ = ["cancel_stale_orders"]
