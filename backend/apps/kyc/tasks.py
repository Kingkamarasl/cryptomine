"""Scheduled compliance tasks.

Both are referenced by `config.celery.PROD_BEAT_SCHEDULE` and are idempotent, so
a missed or duplicated run does no harm.
"""
import logging

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger("apps.kyc.tasks")


@shared_task(name="apps.kyc.tasks.flag_expired_documents")
def flag_expired_documents() -> dict:
    """Expire CDD that has passed its periodic-review date and downgrade the tier.

    Periodic review is an AMLR requirement, not a nicety: a verification from
    four years ago is not evidence of who the customer is today. Expiry must
    reduce privileges automatically rather than waiting for someone to notice.
    """
    from apps.accounts.models import User
    from apps.accounts.signals import user_verification_changed

    from .models import CaseStatus, VerificationCase

    now = timezone.now()
    expired = VerificationCase.objects.filter(
        status=CaseStatus.APPROVED, expires_at__isnull=False, expires_at__lt=now
    ).select_related("user")

    affected_users: set = set()
    count = 0
    with transaction.atomic():
        for case in expired:
            case.status = CaseStatus.EXPIRED
            case.save(update_fields=["status", "updated_at"])
            affected_users.add(case.user)
            count += 1

    for user in affected_users:
        user.kyc_expires_at = None
        user.kyc_approved_at = None
        user.save(update_fields=["kyc_expires_at", "kyc_approved_at", "updated_at"])
        user_verification_changed.send(sender=User, user=user, reason="cdd_expired")

    if count:
        logger.warning("cdd_expired cases=%s users=%s", count, len(affected_users))
    return {"cases_expired": count, "users_downgraded": len(affected_users)}


@shared_task(name="apps.kyc.tasks.apply_retention_policy")
def apply_retention_policy(purge: bool | None = None) -> dict:
    """Purge CDD records past retention and no longer under legal hold.

    Defaults to a dry run unless `KYC_AUTO_PURGE=True`. Automatic deletion of
    identity documents is the kind of action that should be a deliberate
    operational decision, not a side effect of a cron job someone forgot about.
    """
    from .services import purge_eligible_documents

    if purge is None:
        purge = bool(getattr(settings, "KYC_AUTO_PURGE", False))

    ids = purge_eligible_documents(dry_run=not purge)
    level = logger.warning if purge else logger.info
    level(
        "retention_policy mode=%s documents=%s",
        "purge" if purge else "dry_run",
        len(ids),
    )
    return {"purged": purge, "count": len(ids), "document_ids": ids[:100]}


@shared_task(name="apps.kyc.tasks.refresh_overdue_queue_report")
def refresh_overdue_queue_report() -> dict:
    """Log cases past their review SLA.

    Cheap monitoring that makes a stalled queue visible before customers start
    complaining about it.
    """
    from .models import CaseStatus, VerificationCase

    now = timezone.now()
    overdue = VerificationCase.objects.filter(
        status__in=(CaseStatus.SUBMITTED, CaseStatus.IN_REVIEW, CaseStatus.INFO_REQUESTED),
        review_due_at__lt=now,
    ).count()
    waiting = VerificationCase.objects.filter(status=CaseStatus.SUBMITTED).count()

    if overdue:
        logger.warning("kyc_queue_overdue overdue=%s waiting=%s", overdue, waiting)
    return {"overdue": overdue, "waiting_for_first_review": waiting, "checked_at": timezone.now().isoformat()}
