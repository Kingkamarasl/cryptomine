from datetime import timedelta

from django.utils import timezone

from apps.accounts.models import User, UserStatus
from apps.kyc.models import CaseStatus, VerificationCase
from apps.miners.models import VirtualMiner, VirtualMinerStatus
from apps.wallets.models import (
    Deposit,
    DepositStatus,
    WebhookEvent,
    WebhookEventStatus,
    Withdrawal,
    WithdrawalStatus,
)


def get_dashboard_context():
    """Return the operational counters shown on the admin dashboard."""
    last_24h = timezone.now() - timedelta(hours=24)

    return {
        "total_miners": VirtualMiner.objects.count(),
        "active_miners": VirtualMiner.objects.filter(status=VirtualMinerStatus.ACTIVE).count(),
        "total_users": User.objects.count(),
        "active_users": User.objects.filter(status=UserStatus.ACTIVE).count(),
        "kyc_cases_open": VerificationCase.objects.filter(
            status__in=(CaseStatus.SUBMITTED, CaseStatus.IN_REVIEW, CaseStatus.INFO_REQUESTED)
        ).count(),
        "pending_withdrawals": Withdrawal.objects.filter(status=WithdrawalStatus.PENDING_APPROVAL).count(),
        "credited_deposits_unswept": Deposit.objects.filter(
            status=DepositStatus.CREDITED, swept_at__isnull=True, is_sandbox=False
        ).count(),
        "failed_webhooks_24h": WebhookEvent.objects.filter(
            status=WebhookEventStatus.FAILED, created_at__gte=last_24h
        ).count(),
    }
