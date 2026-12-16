import json
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.db.models.functions import TruncDate
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User, UserStatus
from apps.accounts.sms import effective_backend_name, effective_sender_id, get_backend, send_sms
from apps.accrual.models import AccrualEpoch
from apps.backoffice.models import (
    PlatformAnnouncement,
    PlatformSetting,
    ProviderConfig,
    SmsProvider,
    StaffAction,
    StaffActionCategory,
)
from apps.common.context import get_request_id
from apps.common.mailer import effective_email_backend, effective_from_email
from apps.common.mailer import send_mail as send_panel_mail
from apps.common.middleware import client_ip
from apps.common.platform_settings import get_platform_setting, invalidate_platform_setting
from apps.fleet.models import Facility, FacilityStatus, MaintenanceWindow, MiningRig, RigStatus, RigTelemetry
from apps.kyc import services as kyc_services
from apps.kyc.models import VerificationCase
from apps.miners.allocations import (
    miner_has_complete_physical_backing,
    physical_rig_capacity_snapshot,
    reconcile_legacy_miner_backing,
    release_miner_allocations,
)
from apps.miners.models import (
    MinerEvent,
    MinerEventType,
    MinerRigAllocation,
    MinerRigAllocationStatus,
    MinerSku,
    VirtualMiner,
    VirtualMinerStatus,
)
from apps.wallets.fystack import effective_fystack_config
from apps.wallets.models import CustodyApiCall, Deposit, DepositStatus, WebhookEvent, Withdrawal, WithdrawalStatus

from .permissions import IsComplianceReviewer, IsStaff
from .serializers import (
    AnnouncementSerializer,
    LandingContentSerializer,
    UserBulkStatusSerializer,
    CpanelFleetOperationsResponseSerializer,
    CpanelLegacyAllocationReconcileSerializer,
    CpanelLegacyAllocationResponseSerializer,
    CpanelLegacyAllocationResultSerializer,
    CpanelMinerSerializer,
    CpanelMinerSkuSerializer,
    CpanelMinerSkuWriteSerializer,
    CpanelPhysicalAllocationLedgerItemSerializer,
    CpanelRigControlSerializer,
    CpanelRigFaultSerializer,
    CpanelRigSerializer,
    EmailTestSerializer,
    KycDecisionSerializer,
    MinerAdminUpdateSerializer,
    MinerProvisionSerializer,
    SettingUpdateSerializer,
    SmsTestSerializer,
    UserStatusUpdateSerializer,
    WithdrawalDecisionSerializer,
)


class CpanelPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


class CpanelSerializer(serializers.Serializer):
    """Generic OpenAPI placeholder; concrete request validation uses serializers above."""


class CpanelAPIView(APIView):
    """Shared schema/base class for the control-panel APIViews.

    drf-spectacular cannot infer a serializer from a plain APIView. A generic
    serializer keeps every operation documented instead of being silently
    omitted from the OpenAPI schema; action-specific serializers are still
    used for request validation.
    """

    permission_classes = (IsStaff,)
    serializer_class = CpanelSerializer


def audit(request, *, category, action, description="", target_model="", target_id="", target_user=None, before=None, after=None, reason=""):
    return StaffAction.objects.create(
        actor=request.user,
        category=category,
        action=action,
        description=description,
        target_model=target_model,
        target_id=str(target_id or ""),
        target_user=target_user,
        before_state=before or {},
        after_state=after or {},
        reason=reason,
        # REMOTE_ADDR is the proxy's IP behind nginx; client_ip() resolves the
        # real client so AMLR staff-action evidence stays forensically useful.
        ip_address=client_ip(request) or None,
        request_id=get_request_id(),
    )


def _audit_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _audit_state(instance, fields):
    return {field: _audit_value(getattr(instance, field)) for field in fields}


def _parse_iso_datetime(value):
    """Parse an ISO datetime query value; invalid values return None.

    Naive values are treated as UTC. Callers ignore None so a malformed
    filter behaves like an absent one, matching list-view leniency.
    """
    from datetime import UTC, datetime
    from datetime import time as dt_time

    from django.utils.dateparse import parse_date, parse_datetime

    parsed = parse_datetime(value)
    if parsed is None and " " in value:
        # An unencoded "+" in a query string arrives as a space (ISO offsets
        # such as "+00:00"); retry with the offset sign restored.
        head, _, tail = value.rpartition(" ")
        if tail[:1].isdigit():
            parsed = parse_datetime(f"{head}+{tail}")
    if parsed is None:
        parsed_date = parse_date(value)
        if parsed_date is None:
            return None
        parsed = datetime.combine(parsed_date, dt_time.min)
    if timezone.is_naive(parsed):
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


SKU_AUDIT_FIELDS = (
    "name",
    "slug",
    "tier_name",
    "description",
    "marketing_summary",
    "image_url",
    "hardware_class",
    "reference_hardware",
    "algorithm",
    "base_hashrate_ths",
    "base_power_w",
    "base_efficiency_jth",
    "rental_price",
    "billing_period",
    "min_term_periods",
    "max_term_periods",
    "auto_renew_default",
    "reward_mode",
    "fixed_daily_reward",
    "platform_fee_bps",
    "electricity_fee_bps",
    "meter_electricity",
    "pool_fee_passthrough",
    "total_supply",
    "sold_count",
    "requires_kyc_tier",
    "restricted_countries",
    "is_featured",
    "is_active",
    "available_from",
    "available_until",
    "specs",
    "sort_order",
)

MINER_AUDIT_FIELDS = (
    "name",
    "status",
    "term_periods",
    "billing_period",
    "auto_renew",
    "started_at",
    "expires_at",
    "uptime_pct",
    "notes",
    "allocation_note",
    "base_hashrate_ths",
    "bonus_hashrate_ths",
    "effective_hashrate_ths",
    "base_power_w",
    "bonus_power_w",
    "effective_power_w",
    "effective_efficiency_jth",
    "is_sandbox",
)

MINER_STATUS_EVENTS = {
    VirtualMinerStatus.PROVISIONING: MinerEventType.PROVISIONED,
    VirtualMinerStatus.ACTIVE: MinerEventType.STARTED,
    VirtualMinerStatus.PAUSED: MinerEventType.PAUSED,
    VirtualMinerStatus.SUSPENDED: MinerEventType.SUSPENDED,
    VirtualMinerStatus.EXPIRED: MinerEventType.EXPIRED,
    VirtualMinerStatus.TERMINATED: MinerEventType.TERMINATED,
}


def _sku_audit_state(sku):
    state = _audit_state(sku, SKU_AUDIT_FIELDS)
    state["reward_asset"] = sku.reward_asset.slug if sku.reward_asset_id else None
    state["rental_asset"] = sku.rental_asset.slug if sku.rental_asset_id else None
    return state


def _miner_audit_state(miner):
    state = _audit_state(miner, MINER_AUDIT_FIELDS)
    state["user_email"] = miner.user.email if miner.user_id else None
    state["sku"] = miner.sku.slug if miner.sku_id else None
    state["reward_asset"] = miner.reward_asset.slug if miner.reward_asset_id else None
    return state


def _mfa_required_response(request):
    """Sensitive compliance reads (KYC files, withdrawal evidence packs) need
    a second factor even though they are GETs: a stolen staff password alone
    must not unlock passport scans and travel-rule originator data."""
    if not request.user.mfa_enabled:
        return Response(
            {"error": {"code": "mfa_required", "message": "Staff two-factor authentication is required.", "details": {}}},
            status=403,
        )
    return None


_UNCONFIGURED_EMAIL_BACKENDS = frozenset({
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.dummy.EmailBackend",
    "django.core.mail.backends.locmem.EmailBackend",
    "console",
    "dummy",
    "locmem",
})


def _daily_series(model, *, days=14):
    """Zero-filled daily counts by ``created_at`` date, ascending, ending today.

    One aggregate query per model (``TruncDate`` + ``Count``); missing days
    are filled in Python so the chart always receives ``days`` points.
    """
    today = timezone.localdate()
    start_date = today - timedelta(days=days - 1)
    start_dt = timezone.make_aware(datetime.combine(start_date, time.min))
    rows = (
        model.objects.filter(created_at__gte=start_dt)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(count=Count("id"))
        .order_by("day")
    )
    counts = {}
    for row in rows:
        day = row["day"]
        if isinstance(day, datetime):
            day = day.date()
        elif isinstance(day, str):
            day = datetime.fromisoformat(day[:10]).date()
        if day is not None:
            counts[day] = int(row["count"] or 0)
    return [
        {"date": (start_date + timedelta(days=offset)).isoformat(), "count": counts.get(start_date + timedelta(days=offset), 0)}
        for offset in range(days)
    ]


def _provider_health():
    email_backend = effective_email_backend()
    lowered = str(email_backend).lower()
    email_configured = email_backend not in _UNCONFIGURED_EMAIL_BACKENDS and not lowered.endswith(
        (".console.emailbackend", ".dummy.emailbackend", ".locmem.emailbackend")
    )
    try:
        sms_configured = bool(get_backend().is_configured())
    except Exception:  # noqa: BLE001 - a broken backend must not take the overview down
        sms_configured = False
    fystack_cfg = effective_fystack_config()
    return {
        "email_backend": email_backend,
        "email_configured": bool(email_configured),
        "sms_backend": effective_backend_name(),
        "sms_configured": sms_configured,
        "custody_configured": bool(fystack_cfg.get("API_KEY") and fystack_cfg.get("API_SECRET")),
        "field_encryption_configured": bool(getattr(settings, "FIELD_ENCRYPTION_KEY", "")),
    }


def _dashboard_payload():
    epoch = AccrualEpoch.objects.order_by("-period_end", "-period_start").first()
    last_epoch = None
    if epoch is not None:
        last_epoch = {
            "id": str(epoch.pk),
            "algorithm": str(epoch.algorithm),
            "status": str(epoch.status),
            "period_end": epoch.period_end.isoformat() if epoch.period_end else None,
            "distributable_amount": str(epoch.distributable_amount),
            "total_distributed": str(epoch.total_distributed),
        }
    recent_audit = [
        {
            "id": str(row.pk),
            "action": row.action,
            "actor_email": row.actor.email if row.actor_id else "",
            "performed_at": row.performed_at.isoformat() if row.performed_at else None,
            "reason": row.reason or "",
        }
        for row in StaffAction.objects.select_related("actor").order_by("-performed_at")[:5]
    ]
    return {
        "series": {
            "signups": _daily_series(User),
            "withdrawals": _daily_series(Withdrawal),
            "kyc_cases": _daily_series(VerificationCase),
        },
        "last_epoch": last_epoch,
        "recent_audit": recent_audit,
        "provider_health": _provider_health(),
    }


class CpanelSearchView(CpanelAPIView):
    """Global staff search across users, miners, withdrawals and KYC cases."""

    permission_classes = (IsStaff,)

    @extend_schema(
        summary="Global backoffice search",
        parameters=[
            OpenApiParameter(
                name="q",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Search text; queries shorter than 2 characters return empty groups.",
            )
        ],
        responses={200: CpanelSerializer},
    )
    def get(self, request):
        q = (request.query_params.get("q", "") or "").strip()
        if len(q) < 2:
            return Response({"query": q, "users": [], "miners": [], "withdrawals": [], "kyc": []})

        users = [
            {
                "id": str(row.pk),
                "email": row.email,
                "status": row.status,
                "kyc_tier": row.kyc_tier,
                "is_staff": row.is_staff,
            }
            for row in User.objects.filter(email__icontains=q).order_by("-created_at")[:5]
        ]
        miners = [
            {
                "id": str(row.pk),
                "name": row.name,
                "user_email": row.user.email if row.user_id else "",
                "status": row.status,
                "hardware_class": row.sku.hardware_class if row.sku_id else "",
            }
            for row in VirtualMiner.objects.select_related("user", "sku")
            .filter(Q(name__icontains=q) | Q(user__email__icontains=q) | Q(sku__name__icontains=q))
            .order_by("-created_at")[:5]
        ]

        withdrawal_filter = Q(user__email__icontains=q)
        try:
            import uuid

            withdrawal_filter |= Q(id=uuid.UUID(q))
        except (ValueError, AttributeError, TypeError):
            pass
        withdrawals = [
            {
                "id": str(row.pk),
                "user_email": row.user.email if row.user_id else "",
                "asset": row.asset.symbol if row.asset_id else "",
                "amount": str(row.amount),
                "status": row.status,
            }
            for row in Withdrawal.objects.select_related("user", "asset")
            .filter(withdrawal_filter)
            .order_by("-created_at")[:5]
        ]
        kyc = [
            {
                "id": str(row.pk),
                "user_email": row.user.email if row.user_id else "",
                "tier": row.tier,
                "status": row.status,
            }
            for row in VerificationCase.objects.select_related("user")
            .filter(user__email__icontains=q)
            .order_by("-created_at")[:5]
        ]
        return Response({"query": q, "users": users, "miners": miners, "withdrawals": withdrawals, "kyc": kyc})


class CpanelOverviewView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request):
        staff = request.user
        now = timezone.now()
        kyc_queue_statuses = ("submitted", "in_review", "info_requested")
        kyc_open_qs = VerificationCase.objects.filter(status__in=kyc_queue_statuses)
        pending_withdrawals = Withdrawal.objects.filter(status=WithdrawalStatus.PENDING_APPROVAL)
        oldest_pending_at = pending_withdrawals.order_by("requested_at").values_list("requested_at", flat=True).first()
        return Response({
            "staff": {"email": staff.email, "is_superuser": staff.is_superuser},
            "counts": {
                "users": User.objects.count(),
                "active_users": User.objects.filter(status=UserStatus.ACTIVE).count(),
                "miners": VirtualMiner.objects.count(),
                "active_miners": VirtualMiner.objects.filter(status=VirtualMinerStatus.ACTIVE).count(),
                "skus": MinerSku.objects.filter(is_active=True).count(),
                "rigs": MiningRig.objects.count(),
                "facilities": Facility.objects.count(),
                "kyc_open": VerificationCase.objects.filter(status__in=("submitted", "in_review", "info_requested")).count(),
                "withdrawals_pending": Withdrawal.objects.filter(status=WithdrawalStatus.PENDING_APPROVAL).count(),
                "deposits_pending": Deposit.objects.exclude(status__in=(DepositStatus.CONFIRMED, DepositStatus.CREDITED, DepositStatus.IGNORED, DepositStatus.RETURNED)).count(),
                "failed_webhooks": WebhookEvent.objects.filter(status="failed").count(),
            },
            "risk": {
                "custody_api_failures_24h": CustodyApiCall.objects.filter(created_at__gte=timezone.now() - timezone.timedelta(hours=24), succeeded=False).count(),
            },
            "queues": {
                "withdrawals_awaiting_first": pending_withdrawals.filter(approved_by__isnull=True).count(),
                "withdrawals_awaiting_second": pending_withdrawals.filter(approved_by__isnull=False, second_approved_by__isnull=True).count(),
                "withdrawals_oldest_pending_at": oldest_pending_at.isoformat() if oldest_pending_at else None,
                "kyc_open": kyc_open_qs.count(),
                # Canonical VerificationCase.is_overdue is review_due_at < now
                # on an open case; restricted here to the queue statuses above.
                "kyc_overdue": kyc_open_qs.filter(review_due_at__isnull=False, review_due_at__lt=now).count(),
                "failed_webhooks_24h": WebhookEvent.objects.filter(
                    status="failed", created_at__gte=now - timezone.timedelta(hours=24)
                ).count(),
            },
            "dashboard": _dashboard_payload(),
        })


class CpanelUsersView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request):
        qs = User.objects.prefetch_related("groups").all().order_by("-created_at")
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(email__icontains=search)
        status_filter = request.query_params.get("status", "").strip()
        if status_filter:
            qs = qs.filter(status=status_filter)
        kyc_tier_filter = request.query_params.get("kyc_tier", "").strip()
        if kyc_tier_filter:
            try:
                qs = qs.filter(kyc_tier=int(kyc_tier_filter))
            except (TypeError, ValueError):
                pass  # Invalid values are ignored, matching list-view leniency.
        is_staff_filter = request.query_params.get("is_staff", "")
        if is_staff_filter in ("true", "false"):
            qs = qs.filter(is_staff=is_staff_filter == "true")
        paginator = CpanelPagination()
        page = paginator.paginate_queryset(qs, request)
        rows = [{
            "id": str(row.pk), "email": row.email, "status": row.status,
            "kyc_tier": row.kyc_tier, "is_staff": row.is_staff,
            "is_superuser": row.is_superuser, "mfa_enabled": row.mfa_enabled,
            "groups": list(row.groups.values_list("name", flat=True)),
            "can_withdraw": row.can_withdraw, "can_rent": row.can_rent,
            "country_of_residence": row.country_of_residence,
            "created_at": row.created_at, "last_login": row.last_login,
        } for row in page]
        return paginator.get_paginated_response(rows)


LANDING_CONTENT_KEY = "landing.content"


def _landing_defaults():
    """Fallback copy mirroring the shipped Landing.tsx constants."""
    return {
        "hero_badge": "",
        "hero_title": "",
        "hero_title_accent": "",
        "hero_subtitle": "",
        "steps": [],
        "transparency": [],
        "security": [],
    }


def _landing_content():
    stored = get_platform_setting(LANDING_CONTENT_KEY, None)
    merged = _landing_defaults()
    if isinstance(stored, dict):
        for key in list(merged):
            value = stored.get(key)
            if value not in (None, ""):
                merged[key] = value
    return merged


class CpanelLandingContentView(CpanelAPIView):
    """Admin-editable landing page copy.

    Stored as a JSON PlatformSetting (`landing.content`). Marketing copy is not
    money movement, so single-author edit + audit log is sufficient; every save
    records before/after state in StaffAction. The public side reads it through
    GET /api/v1/meta/ -> marketing.
    """

    permission_classes = (IsStaff,)

    def get(self, request):
        row = PlatformSetting.objects.filter(key=LANDING_CONTENT_KEY).first()
        meta = {}
        if row is not None:
            meta = {
                "description": row.description,
                "updated_at": row.updated_at,
                "is_active": row.is_active,
            }
        return Response({"content": _landing_content(), "meta": meta})

    def patch(self, request):
        incoming = LandingContentSerializer(data=request.data or {})
        incoming.is_valid(raise_exception=True)
        updates = dict(incoming.validated_data)
        if not updates:
            return Response(
                {"error": {"code": "empty_payload", "message": "No fields to save.", "details": {}}},
                status=400,
            )
        reason = str(request.data.get("reason", "") or "").strip()[:255] or "Landing content update"

        current = _landing_content()
        before = dict(current)
        current.update(updates)
        payload = json.dumps(current, separators=(",", ":"))

        row, created = PlatformSetting.objects.get_or_create(
            key=LANDING_CONTENT_KEY,
            defaults={
                "value": payload,
                "value_type": "json",
                "category": "marketing",
                "description": "Editable landing-page copy shown on the public marketing site.",
            },
        )
        if not created:
            row.value = payload
            row.save(update_fields=["value", "updated_at"])
        invalidate_platform_setting(LANDING_CONTENT_KEY)

        from django.core.cache import cache as django_cache

        django_cache.delete("platform-meta")

        audit(
            request,
            category=StaffActionCategory.CONFIG,
            action="landing.content_update",
            target_model="backoffice.PlatformSetting",
            target_id=str(row.pk),
            before=before,
            after=current,
            reason=reason,
        )
        return Response({"content": current, "key": LANDING_CONTENT_KEY})


class CpanelUserDetailView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request, user_id):
        """Customer 360: profile, balances, miners, orders, ledger history, KYC, security."""
        from apps.accounts.models import SecurityEvent
        from apps.kyc.models import VerificationCase
        from apps.ledger.models import Account, EntryLine
        from apps.orders.models import Order
        from apps.wallets.models import Deposit

        user_row = User.objects.filter(pk=user_id).first()
        if user_row is None:
            return Response({"error": {"code": "not_found", "message": "User not found.", "details": {}}}, status=404)

        profile = {
            "id": str(user_row.pk),
            "email": user_row.email,
            "display_name": user_row.display_name,
            "phone": user_row.phone,
            "status": user_row.status,
            "kyc_tier": user_row.kyc_tier,
            "mfa_enabled": user_row.mfa_enabled,
            "risk_score": user_row.risk_score,
            "country_of_residence": user_row.country_of_residence,
            "is_staff": user_row.is_staff,
            "is_superuser": user_row.is_superuser,
            "can_withdraw": user_row.can_withdraw,
            "can_rent": user_row.can_rent,
            "withdrawal_lock_until": user_row.withdrawal_lock_until,
            "email_verified_at": user_row.email_verified_at,
            "created_at": user_row.created_at,
            "last_login": user_row.last_login,
            "last_login_ip": user_row.last_login_ip,
            "login_count": user_row.login_count,
            "internal_notes": user_row.internal_notes,
            "suspended_reason": user_row.suspended_reason,
            "referral_code": user_row.referral_code,
            "acquisition_source": user_row.acquisition_source,
        }

        balances = []
        for acct in Account.objects.filter(owner_user=user_row).select_related("asset").order_by("account_type", "code")[:40]:
            balances.append({
                "id": str(acct.pk),
                "code": acct.code,
                "name": acct.name,
                "account_type": acct.account_type,
                "asset": acct.asset.slug if acct.asset_id else None,
                "balance": str(acct.balance_cached),
                "status": acct.status,
                "enforce_non_negative": acct.enforce_non_negative,
                "updated_at": acct.balance_updated_at,
            })

        miners = []
        for miner in VirtualMiner.objects.filter(user=user_row).select_related("sku")[:100]:
            miners.append({
                "id": str(miner.pk),
                "name": miner.name,
                "sku_name": miner.sku.name if miner.sku_id else "",
                "status": miner.status,
                "algorithm": miner.algorithm,
                "effective_hashrate_ths": str(miner.effective_hashrate_ths),
                "uptime_pct": str(miner.uptime_pct),
                "started_at": miner.started_at,
                "expires_at": miner.expires_at,
                "is_sandbox": miner.is_sandbox,
            })

        orders = []
        for order in Order.objects.filter(user=user_row).order_by("-created_at")[:50]:
            orders.append({
                "id": str(order.pk),
                "number": getattr(order, "number", "") or str(order.pk)[:8],
                "status": order.status,
                "order_type": getattr(order, "order_type", ""),
                "total_amount": str(getattr(order, "total_amount", "")),
                "currency": getattr(order, "currency", ""),
                "created_at": order.created_at,
            })

        recent_transactions = []
        lines = (
            EntryLine.objects.filter(account__owner_user=user_row)
            .select_related("entry", "account", "asset")
            .order_by("-created_at")[:50]
        )
        for line in lines:
            entry = line.entry
            recent_transactions.append({
                "id": str(line.pk),
                "entry_id": str(entry.pk),
                "entry_type": entry.entry_type,
                "status": entry.status,
                "description": entry.description,
                "amount": str(line.amount),
                "asset": line.asset.slug if line.asset_id else (entry.fx_currency or ""),
                "running_balance_after": str(line.running_balance_after),
                "posted_at": entry.posted_at,
                "created_at": line.created_at,
            })

        deposits = []
        for dep in Deposit.objects.filter(user=user_row).select_related("asset").order_by("-created_at")[:25]:
            deposits.append({
                "id": str(dep.pk),
                "tx_hash": dep.tx_hash,
                "asset": dep.asset.slug if dep.asset_id else "",
                "confirmations": dep.confirmations,
                "confirmations_required": dep.confirmations_required,
                "status": dep.status,
                "requires_review": dep.requires_review,
                "risk_flags": dep.risk_flags,
                "first_seen_at": dep.first_seen_at,
                "credited_at": dep.credited_at,
            })

        withdrawals = []
        for wd in Withdrawal.objects.filter(user=user_row).select_related("asset").order_by("-requested_at")[:25]:
            withdrawals.append({
                "id": str(wd.pk),
                "asset": wd.asset.slug if wd.asset_id else "",
                "amount": str(wd.amount),
                "status": wd.status,
                "destination_address": wd.destination_address,
                "requested_at": wd.requested_at,
                "approved_at": wd.approved_at,
                "confirmed_at": wd.confirmed_at,
                "rejection_reason": wd.rejection_reason,
                "tx_hash": wd.tx_hash,
            })

        kyc_cases = []
        for case in VerificationCase.objects.filter(user=user_row).order_by("-created_at")[:10]:
            kyc_cases.append({
                "id": str(case.pk),
                "tier": case.tier,
                "status": case.status,
                "risk_level": getattr(case, "risk_level", ""),
                "created_at": case.created_at,
                "decided_at": getattr(case, "decided_at", None),
            })

        security_events = []
        for event in SecurityEvent.objects.filter(user=user_row).order_by("-created_at")[:25]:
            security_events.append({
                "id": str(event.pk),
                "event_type": event.event_type,
                "severity": event.severity,
                "description": event.description,
                "ip_address": event.ip_address,
                "resolved": event.resolved,
                "created_at": event.created_at,
            })

        totals = {
            "miner_count": len(miners),
            "active_miners": sum(1 for m in miners if m["status"] == VirtualMinerStatus.ACTIVE),
            "order_count": Order.objects.filter(user=user_row).count(),
            "deposit_count": len(deposits),
            "withdrawal_count": len(withdrawals),
            "open_security_events": SecurityEvent.objects.filter(user=user_row, resolved=False).count(),
        }

        return Response({
            "profile": profile,
            "balances": balances,
            "miners": miners,
            "orders": orders,
            "transactions": recent_transactions,
            "deposits": deposits,
            "withdrawals": withdrawals,
            "kyc_cases": kyc_cases,
            "security_events": security_events,
            "totals": totals,
        })

    def patch(self, request, user_id):
        # Freezing/unfreezing is a compliance action, not general staff work:
        # a non-compliance staffer must not unfreeze a fraud-suspended account.
        if not (
            request.user.is_superuser
            or request.user.groups.filter(name="compliance").exists()
        ):
            return Response(
                {"error": {"code": "permission_denied", "message": "Compliance role required.", "details": {}}},
                status=403,
            )
        serializer = UserStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            return Response({"error": {"code": "not_found", "message": "User not found.", "details": {}}}, status=404)
        before = {"status": user.status}
        user.status = serializer.validated_data["status"]
        user.save(update_fields=["status", "updated_at"])
        if user.status in (UserStatus.SUSPENDED, UserStatus.FROZEN):
            from apps.accounts.services import revoke_all_sessions

            revoke_all_sessions(user)
        audit(request, category=StaffActionCategory.ACCOUNT, action="user.status_change", target_model="accounts.User", target_id=user.pk,
              target_user=user, before=before, after={"status": user.status}, reason=serializer.validated_data["reason"])
        return Response({"id": str(user.pk), "status": user.status})


class CpanelUsersBulkActionView(CpanelAPIView):
    """Bulk block/unfreeze/suspend with compliance gating and audit trail."""

    permission_classes = (IsStaff,)

    def post(self, request):
        if not (
            request.user.is_superuser
            or request.user.groups.filter(name="compliance").exists()
        ):
            return Response(
                {"error": {"code": "permission_denied", "message": "Compliance role required.", "details": {}}},
                status=403,
            )
        serializer = UserBulkStatusSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        user_ids = [str(uid) for uid in serializer.validated_data["user_ids"]]
        new_status = serializer.validated_data["status"]
        reason = serializer.validated_data["reason"]

        from apps.accounts.services import revoke_all_sessions

        targets = list(User.objects.filter(pk__in=user_ids))
        found_ids = {str(u.pk) for u in targets}
        skipped_self = [uid for uid in user_ids if uid == str(request.user.pk)]
        targets = [u for u in targets if str(u.pk) != str(request.user.pk)]

        updated = []
        for user_row in targets:
            before = {"status": user_row.status}
            user_row.status = new_status
            user_row.save(update_fields=["status", "updated_at"])
            if user_row.status in (UserStatus.SUSPENDED, UserStatus.FROZEN, UserStatus.BANNED):
                revoke_all_sessions(user_row)
            audit(
                request,
                category=StaffActionCategory.ACCOUNT,
                action="user.bulk_status_change",
                target_model="accounts.User",
                target_id=user_row.pk,
                target_user=user_row,
                before=before,
                after={"status": user_row.status},
                reason=reason,
            )
            updated.append({"id": str(user_row.pk), "email": user_row.email, "status": user_row.status})

        return Response({
            "updated": updated,
            "not_found": [uid for uid in user_ids if uid not in found_ids],
            "skipped_self": skipped_self,
        })


class CpanelMinerSkusView(CpanelAPIView):
    """Miner catalogue administration. Includes inactive and retired SKUs."""

    permission_classes = (IsStaff,)

    @extend_schema(summary="List miner SKUs", responses={200: CpanelMinerSkuSerializer(many=True)})
    def get(self, request):
        qs = MinerSku.objects.select_related("reward_asset", "rental_asset").all().order_by(
            "sort_order", "name"
        )
        return Response(CpanelMinerSkuSerializer(qs, many=True).data)

    @extend_schema(
        summary="Create a miner SKU",
        request=CpanelMinerSkuWriteSerializer,
        responses={201: CpanelMinerSkuSerializer},
    )
    @transaction.atomic
    def post(self, request):
        serializer = CpanelMinerSkuWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data.pop("reason")
        sku = serializer.save()
        audit(
            request,
            category=StaffActionCategory.FLEET,
            action="miner_sku.create",
            description=f"Created miner SKU {sku.slug}.",
            target_model="miners.MinerSku",
            target_id=sku.pk,
            after=_sku_audit_state(sku),
            reason=reason,
        )
        return Response(CpanelMinerSkuSerializer(sku).data, status=status.HTTP_201_CREATED)


class CpanelMinerSkuDetailView(CpanelAPIView):
    """Update a catalogue SKU. Existing miner contracts keep their copied terms."""

    permission_classes = (IsStaff,)

    @extend_schema(
        summary="Update a miner SKU",
        request=CpanelMinerSkuWriteSerializer,
        responses={200: CpanelMinerSkuSerializer},
    )
    @transaction.atomic
    def patch(self, request, sku_id):
        sku = (
            MinerSku.objects.select_for_update()
            .select_related("reward_asset", "rental_asset")
            .filter(pk=sku_id)
            .first()
        )
        if sku is None:
            return Response({"error": {"code": "not_found", "message": "Miner SKU not found.", "details": {}}}, status=404)

        serializer = CpanelMinerSkuWriteSerializer(sku, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data.pop("reason")
        before = _sku_audit_state(sku)
        sku = serializer.save()
        audit(
            request,
            category=StaffActionCategory.FLEET,
            action="miner_sku.update",
            description=f"Updated miner SKU {sku.slug}. Existing contracts are unchanged.",
            target_model="miners.MinerSku",
            target_id=sku.pk,
            before=before,
            after=_sku_audit_state(sku),
            reason=reason,
        )
        return Response(CpanelMinerSkuSerializer(sku).data)


class CpanelMinersView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request):
        qs = VirtualMiner.objects.select_related("user", "sku", "reward_asset").all().order_by("-created_at")
        hardware_class_filter = request.query_params.get("hardware_class", "").strip()
        if hardware_class_filter:
            qs = qs.filter(sku__hardware_class=hardware_class_filter)
        status_filter = request.query_params.get("status", "").strip()
        if status_filter:
            qs = qs.filter(status=status_filter)
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(name__icontains=search) | qs.filter(user__email__icontains=search)
        paginator = CpanelPagination()
        page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response(CpanelMinerSerializer(page, many=True).data)

    @extend_schema(
        summary="Provision a customer miner",
        description="Creates a VirtualMiner from a catalogue SKU, copying its contract figures.",
        request=MinerProvisionSerializer,
        responses={201: CpanelMinerSerializer},
    )
    @transaction.atomic
    def post(self, request):
        serializer = MinerProvisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        email = data.pop("user_email")
        sku = data.pop("sku")
        reason = data.pop("reason")

        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            return Response({"error": {"code": "not_found", "message": "Customer not found.", "details": {}}}, status=404)
        # Staff may never provision earning contracts for their own account,
        # and provisioning consumes catalogue capacity like a paid order does.
        if user.pk == request.user.pk:
            return Response(
                {"error": {"code": "self_provision_forbidden", "message": "Staff cannot provision miners for their own account.", "details": {}}},
                status=400,
            )
        sku = MinerSku.objects.select_for_update().get(pk=sku.pk)
        if sku.total_supply is not None and sku.sold_count + 1 > sku.total_supply:
            return Response(
                {"error": {"code": "capacity_exhausted", "message": "This SKU has no remaining capacity.", "details": {}}},
                status=409,
            )

        status_value = data.pop("status", VirtualMinerStatus.PROVISIONING)
        is_sandbox = data.pop("is_sandbox", False)
        if not is_sandbox and status_value != VirtualMinerStatus.PROVISIONING:
            return Response(
                {
                    "error": {
                        "code": "physical_capacity_required",
                        "message": "A real earning miner must be created through a paid order with a physical rig reservation.",
                        "details": {},
                    }
                },
                status=409,
            )
        now = timezone.now()
        started_at = data.pop("started_at", None)
        if status_value == VirtualMinerStatus.ACTIVE and started_at is None:
            started_at = now
        billing_period = data.pop("billing_period", "") or sku.billing_period
        auto_renew = data.pop("auto_renew", sku.auto_renew_default)

        miner = VirtualMiner.objects.create(
            user=user,
            sku=sku,
            name=data.pop("name", ""),
            status=status_value,
            algorithm=sku.algorithm,
            reward_asset=sku.reward_asset,
            base_hashrate_ths=sku.base_hashrate_ths,
            bonus_hashrate_ths=0,
            effective_hashrate_ths=sku.base_hashrate_ths,
            base_power_w=sku.base_power_w,
            bonus_power_w=0,
            effective_power_w=sku.base_power_w,
            effective_efficiency_jth=sku.base_efficiency_jth,
            term_periods=data.pop("term_periods", 1),
            billing_period=billing_period,
            auto_renew=auto_renew,
            provisioned_at=now,
            started_at=started_at,
            expires_at=data.pop("expires_at", None),
            notes=data.pop("notes", ""),
            allocation_note=data.pop("allocation_note", ""),
            is_sandbox=is_sandbox,
        )

        MinerEvent.objects.create(
            miner=miner,
            event_type=MinerEventType.PROVISIONED,
            description=f"Provisioned {sku.name} for {user.email} by staff.",
            data={
                "sku": sku.slug,
                "status": miner.status,
                "is_sandbox": miner.is_sandbox,
                "reason": reason,
            },
            actor=request.user,
            visible_to_customer=True,
        )
        sku.sold_count += 1
        sku.save(update_fields=["sold_count", "updated_at"])
        audit(
            request,
            category=StaffActionCategory.FLEET,
            action="miner.provision",
            description=f"Provisioned miner {miner.pk} for {user.email} from SKU {sku.slug}.",
            target_model="miners.VirtualMiner",
            target_id=miner.pk,
            target_user=user,
            after=_miner_audit_state(miner),
            reason=reason,
        )
        return Response(CpanelMinerSerializer(miner).data, status=status.HTTP_201_CREATED)


class CpanelLegacyAllocationReconciliationView(CpanelAPIView):
    """List unbacked legacy miners and eligible real rigs for manual reconciliation."""

    permission_classes = (IsStaff,)

    @extend_schema(
        summary="List legacy miners needing physical backing",
        parameters=[
            OpenApiParameter(
                name="miner_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.QUERY,
                required=False,
                description="When supplied, include eligible physical rigs for this unbacked miner.",
            )
        ],
        responses={200: CpanelLegacyAllocationResponseSerializer},
    )
    def get(self, request):
        now = timezone.now()
        statuses = (
            VirtualMinerStatus.ACTIVE,
            VirtualMinerStatus.PAUSED,
            VirtualMinerStatus.SUSPENDED,
        )
        miners = list(
            VirtualMiner.objects.filter(is_sandbox=False, status__in=statuses)
            .select_related("user", "sku")
            .prefetch_related("allocated_rigs")
            .order_by("created_at")
        )

        reconcilable = []
        manual_review_required = 0
        for miner in miners:
            if miner.expires_at is not None and miner.expires_at <= now:
                manual_review_required += 1
                continue
            if MinerRigAllocation.objects.filter(
                miner=miner,
                status=MinerRigAllocationStatus.RESERVED,
            ).exists():
                manual_review_required += 1
                continue
            if not miner_has_complete_physical_backing(miner):
                reconcilable.append(miner)

        selected_miner_id = request.query_params.get("miner_id")
        selected_miner = next(
            (miner for miner in reconcilable if str(miner.pk) == str(selected_miner_id)),
            None,
        )
        if selected_miner_id and selected_miner is None:
            return Response(
                {"detail": "This contract is not available for physical backing reconciliation."},
                status=status.HTTP_404_NOT_FOUND,
            )

        eligible_rigs = []
        current_active_by_rig: dict[str, Decimal] = {}
        current_rigs_payload = []
        if selected_miner:
            current_allocations = list(
                MinerRigAllocation.objects.filter(
                    miner=selected_miner,
                    status=MinerRigAllocationStatus.ACTIVE,
                ).select_related("rig__facility")
                .order_by("rig__facility__code", "rig__name")
            )
            for allocation in current_allocations:
                rig_key = str(allocation.rig_id)
                current_active_by_rig[rig_key] = (
                    current_active_by_rig.get(rig_key, Decimal("0"))
                    + Decimal(allocation.reserved_hashrate_ths)
                )

            linked_rigs = {
                str(rig.pk): rig
                for rig in selected_miner.allocated_rigs.select_related("facility").all()
            }
            for allocation in current_allocations:
                linked_rigs[str(allocation.rig_id)] = allocation.rig

            for rig_id, rig in sorted(
                linked_rigs.items(),
                key=lambda item: (item[1].facility.code, item[1].name),
            ):
                current_amount = current_active_by_rig.get(rig_id)
                conservative_legacy_claim = current_amount is None
                if conservative_legacy_claim:
                    current_amount = Decimal(selected_miner.effective_hashrate_ths)
                current_rigs_payload.append(
                    {
                        "id": rig.pk,
                        "name": rig.name,
                        "serial_number": rig.serial_number,
                        "facility_code": rig.facility.code,
                        "status": rig.status,
                        "allocated_hashrate_ths": current_amount,
                        "conservative_legacy_claim": conservative_legacy_claim,
                    }
                )

            rigs = MiningRig.objects.select_related("facility").filter(
                algorithm__iexact=selected_miner.algorithm,
                status=RigStatus.ONLINE,
                is_sellable=True,
                sellable_hashrate_ths__gt=0,
                retired_at__isnull=True,
                facility__status=FacilityStatus.OPERATIONAL,
            ).order_by("facility__code", "name")
            for rig in rigs:
                capacity = physical_rig_capacity_snapshot(
                    rig,
                    now=now,
                    exclude_miner_id=selected_miner.pk,
                )
                if capacity is None:
                    continue
                own_previous = current_active_by_rig.get(str(rig.pk), Decimal("0"))
                available = max(
                    Decimal("0"),
                    capacity["sellable_hashrate_ths"]
                    - capacity["committed_hashrate_ths"]
                    + own_previous,
                )
                if available <= 0:
                    continue
                latest_real = RigTelemetry.objects.filter(
                    rig=rig,
                    source__in=("rig_agent", "rig_http"),
                    recorded_at__gte=now - timedelta(minutes=15),
                    recorded_at__lte=now,
                    is_mining=True,
                    hashrate_ths__gt=0,
                ).order_by("-recorded_at").first()
                if latest_real is None:
                    continue
                eligible_rigs.append(
                    {
                        "id": rig.pk,
                        "name": rig.name,
                        "serial_number": rig.serial_number,
                        "facility_code": rig.facility.code,
                        "facility_name": rig.facility.name,
                        "country": rig.facility.country,
                        "algorithm": rig.algorithm,
                        "status": rig.status,
                        "fresh_real_hashrate_ths": capacity["fresh_real_hashrate_ths"],
                        "committed_hashrate_ths": max(
                            Decimal("0"),
                            capacity["committed_hashrate_ths"] - own_previous,
                        ),
                        "available_hashrate_ths": available,
                        "telemetry_source": latest_real.source,
                    }
                )

        payload = {
            "unbacked_miners": [
                {
                    "id": miner.pk,
                    "user_email": miner.user.email,
                    "miner_name": miner.name,
                    "sku_name": miner.sku.name,
                    "algorithm": miner.algorithm,
                    "status": miner.status,
                    "effective_hashrate_ths": miner.effective_hashrate_ths,
                    "expires_at": miner.expires_at,
                    "created_at": miner.created_at,
                    "current_rigs": (
                        current_rigs_payload if selected_miner and miner.pk == selected_miner.pk else []
                    ),
                }
                for miner in reconcilable
            ],
            "eligible_rigs": eligible_rigs,
            "selected_miner_id": selected_miner_id,
            "manual_review_required": manual_review_required,
        }
        response_serializer = CpanelLegacyAllocationResponseSerializer(data=payload)
        response_serializer.is_valid(raise_exception=True)
        return Response(response_serializer.data)


class CpanelLegacyAllocationReconciliationDetailView(CpanelAPIView):
    """Apply a reviewed, exact-TH/s mapping for an existing unlinked contract."""

    permission_classes = (IsStaff,)

    @extend_schema(
        summary="Reconcile a legacy miner to physical rigs",
        request=CpanelLegacyAllocationReconcileSerializer,
        responses={200: CpanelLegacyAllocationResultSerializer},
    )
    @transaction.atomic
    def post(self, request, miner_id):
        serializer = CpanelLegacyAllocationReconcileSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        miner = (
            VirtualMiner.objects.select_for_update()
            .select_related("user")
            .filter(pk=miner_id)
            .first()
        )
        if miner is None:
            return Response({"detail": "Miner not found."}, status=status.HTTP_404_NOT_FOUND)

        previous_allocations = list(
            MinerRigAllocation.objects.filter(
                miner=miner,
                status=MinerRigAllocationStatus.ACTIVE,
            ).select_related("rig__facility").order_by("rig__facility__code", "rig__name")
        )
        previous_by_rig = {
            str(row.rig_id): Decimal("0") for row in previous_allocations
        }
        for row in previous_allocations:
            previous_by_rig[str(row.rig_id)] += Decimal(row.reserved_hashrate_ths)
        previous_rigs = {
            str(rig.pk): rig
            for rig in miner.allocated_rigs.select_related("facility").all()
        }
        for row in previous_allocations:
            previous_rigs[str(row.rig_id)] = row.rig
        before_mapping = [
            {
                "rig_id": rig_id,
                "rig_name": rig.name,
                "serial_number": rig.serial_number,
                "hashrate_ths": str(
                    previous_by_rig.get(rig_id)
                    or Decimal(miner.effective_hashrate_ths)
                ),
                "conservative_legacy_claim": rig_id not in previous_by_rig,
            }
            for rig_id, rig in previous_rigs.items()
        ]
        before = {
            "status": miner.status,
            "effective_hashrate_ths": str(miner.effective_hashrate_ths),
            "physical_allocations": before_mapping,
        }
        allocations, released_allocations = reconcile_legacy_miner_backing(
            miner.pk,
            [
                {
                    "rig_id": item["rig_id"],
                    "hashrate_ths": item["hashrate_ths"],
                }
                for item in data["allocations"]
            ],
            reason=data["reason"],
        )
        miner.refresh_from_db()
        allocation_state = [
            {
                "allocation_id": str(item.pk),
                "rig_id": str(item.rig_id),
                "rig_name": item.rig.name,
                "hashrate_ths": str(item.reserved_hashrate_ths),
            }
            for item in allocations
        ]
        released_state = [
            {
                "allocation_id": str(item.pk),
                "rig_id": str(item.rig_id),
                "rig_name": item.rig.name,
                "hashrate_ths": str(item.reserved_hashrate_ths),
            }
            for item in released_allocations
        ]
        MinerEvent.objects.create(
            miner=miner,
            event_type=MinerEventType.RIG_REALLOCATED,
            description="Physical backing was reviewed and updated by the fleet operations team.",
            data={
                "action": "legacy_allocation_reconciled",
                "previous_allocations": before_mapping,
                "released_allocation_rows": released_state,
                "allocations": allocation_state,
                "reason": data["reason"],
            },
            actor=request.user,
            visible_to_customer=True,
        )
        audit(
            request,
            category=StaffActionCategory.FLEET,
            action="miner.physical_allocation_reconciled",
            description=f"Reconciled physical backing for miner {miner.pk} ({miner.user.email}).",
            target_model="miners.VirtualMiner",
            target_id=miner.pk,
            target_user=miner.user,
            before=before,
            after={
                "status": miner.status,
                "effective_hashrate_ths": str(miner.effective_hashrate_ths),
                "physical_allocations": allocation_state,
                "released_allocation_rows": released_state,
            },
            reason=data["reason"],
        )
        return Response(
            {
                "miner_id": str(miner.pk),
                "status": miner.status,
                "effective_hashrate_ths": str(miner.effective_hashrate_ths),
                "allocated_hashrate_ths": str(
                    sum((item.reserved_hashrate_ths for item in allocations), Decimal("0"))
                ),
                "allocations": allocation_state,
            },
            status=status.HTTP_200_OK,
        )


class CpanelMinerDetailView(CpanelAPIView):
    permission_classes = (IsStaff,)

    @extend_schema(
        summary="Update a provisioned miner",
        description=(
            "Update editable contract fields. SKU, algorithm, reward asset and effective "
            "hashrate are copied at provision time and cannot be overwritten here."
        ),
        request=MinerAdminUpdateSerializer,
        responses={200: CpanelMinerSerializer},
    )
    @transaction.atomic
    def patch(self, request, miner_id):
        miner = (
            VirtualMiner.objects.select_for_update()
            .select_related("user", "sku", "reward_asset")
            .filter(pk=miner_id)
            .first()
        )
        if miner is None:
            return Response({"error": {"code": "not_found", "message": "Miner not found.", "details": {}}}, status=404)

        serializer = MinerAdminUpdateSerializer(data=request.data, context={"miner": miner})
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        reason = data.pop("reason")

        before = _miner_audit_state(miner)
        status_changed = "status" in data and data["status"] != miner.status
        if data.get("status") == VirtualMinerStatus.ACTIVE and not miner_has_complete_physical_backing(miner):
            return Response(
                {
                    "error": {
                        "code": "physical_capacity_required",
                        "message": "A miner can only be activated when its full hashrate is backed by healthy physical rigs with fresh real telemetry.",
                        "details": {},
                    }
                },
                status=409,
            )
        update_fields = set(data)
        for field, value in data.items():
            setattr(miner, field, value)

        now = timezone.now()
        if "status" in data:
            if miner.status == VirtualMinerStatus.SUSPENDED and miner.paused_at is None:
                miner.paused_at = now
                update_fields.add("paused_at")
            if miner.status == VirtualMinerStatus.TERMINATED and miner.terminated_at is None:
                miner.terminated_at = now
                update_fields.add("terminated_at")
            if miner.status == VirtualMinerStatus.ACTIVE and miner.started_at is None:
                miner.started_at = now
                update_fields.add("started_at")

        miner.save(update_fields=[*sorted(update_fields), "updated_at"])

        if status_changed and miner.status in (VirtualMinerStatus.EXPIRED, VirtualMinerStatus.TERMINATED):
            release_miner_allocations(miner, reason=f"contract_{miner.status}")

        if status_changed:
            event_type = MINER_STATUS_EVENTS[miner.status]
            if before["status"] in (VirtualMinerStatus.PAUSED, VirtualMinerStatus.SUSPENDED) and (
                miner.status == VirtualMinerStatus.ACTIVE
            ):
                event_type = MinerEventType.RESUMED
            MinerEvent.objects.create(
                miner=miner,
                event_type=event_type,
                description=f"Status changed from {before['status']} to {miner.status} by staff.",
                data={"before": before["status"], "after": miner.status, "reason": reason},
                actor=request.user,
                visible_to_customer=True,
            )

        audit(
            request,
            category=StaffActionCategory.FLEET,
            action="miner.status_change" if set(data) == {"status"} else "miner.update",
            description=f"Updated miner {miner.pk} ({miner.user.email}).",
            target_model="miners.VirtualMiner",
            target_id=miner.pk,
            target_user=miner.user,
            before=before,
            after=_miner_audit_state(miner),
            reason=reason,
        )
        return Response(CpanelMinerSerializer(miner).data)


RIG_AUDIT_FIELDS = (
    "status",
    "operating_mode",
    "fan_mode",
    "manual_fan_pct",
    "temp_limit_c",
    "fault_state",
    "fault_board",
    "fault_details",
    "is_sellable",
    "sellable_hashrate_ths",
)


def _rig_audit_state(rig):
    state = _audit_state(rig, RIG_AUDIT_FIELDS)
    state["facility"] = rig.facility.code if rig.facility_id else None
    return state


def _record_rig_miner_events(rig, *, description, data, actor):
    """Mirror a rig-level change onto every allocated miner's timeline.

    ``MinerEvent.miner`` is NOT NULL, so a rig event cannot exist without a
    miner: one event is written per allocated miner. Rigs with no allocations
    rely on the StaffAction audit row alone.
    """
    events = [
        MinerEvent(
            miner=miner,
            event_type=MinerEventType.HASHRATE_CHANGED,
            description=description,
            data=data,
            actor=actor,
            visible_to_customer=False,
        )
        for miner in rig.allocated_miners.all()
    ]
    if events:
        MinerEvent.objects.bulk_create(events)


class CpanelFleetOperationsView(CpanelAPIView):
    """Read-only operational health summary, grouped by physical facility."""

    permission_classes = (IsStaff,)

    @extend_schema(
        summary="Get physical fleet operations health",
        description=(
            "Summarizes rig status, real telemetry freshness, collector errors and "
            "active maintenance. Simulator samples are never counted as real telemetry."
        ),
        responses={200: CpanelFleetOperationsResponseSerializer},
    )
    def get(self, request):
        now = timezone.now()
        freshness_cutoff = now - timedelta(minutes=15)
        facilities = Facility.objects.prefetch_related(
            Prefetch(
                "rigs__telemetry",
                queryset=RigTelemetry.objects.order_by("-recorded_at")[:1],
                to_attr="latest_health_telemetry",
            ),
            Prefetch(
                "rigs__maintenance_windows",
                queryset=MaintenanceWindow.objects.filter(started_at__lte=now, ended_at__isnull=True),
                to_attr="active_health_maintenance",
            ),
            Prefetch(
                "maintenance_windows",
                queryset=MaintenanceWindow.objects.filter(started_at__lte=now, ended_at__isnull=True),
                to_attr="active_health_maintenance",
            ),
        ).order_by("code")
        facility_rows = []
        totals = {
            "facilities": facilities.count(),
            "rigs": 0,
            "online": 0,
            "degraded": 0,
            "offline": 0,
            "maintenance": 0,
            "retired": 0,
            "real_telemetry_fresh": 0,
            "simulator_latest": 0,
            "telemetry_stale_or_missing": 0,
            "collector_errors": 0,
            "active_maintenance_windows": 0,
        }

        for facility in facilities:
            rigs = list(facility.rigs.all())
            counts = {
                "total": len(rigs),
                "online": 0,
                "degraded": 0,
                "offline": 0,
                "maintenance": 0,
                "retired": 0,
                "real_telemetry_fresh": 0,
                "simulator_latest": 0,
                "telemetry_stale_or_missing": 0,
                "collector_errors": 0,
            }
            rig_rows = []
            for rig in rigs:
                status_key = rig.status if rig.status in counts else "offline"
                counts[status_key] += 1
                latest = next(iter(rig.latest_health_telemetry), None)
                real_fresh = bool(
                    latest
                    and latest.source in ("rig_agent", "rig_http")
                    and freshness_cutoff <= latest.recorded_at <= now
                    and latest.is_mining
                    and latest.hashrate_ths > 0
                )
                if real_fresh:
                    counts["real_telemetry_fresh"] += 1
                elif latest and latest.source == "simulator":
                    counts["simulator_latest"] += 1
                else:
                    counts["telemetry_stale_or_missing"] += 1
                collector_error = rig.last_collector_status == "error"
                if collector_error:
                    counts["collector_errors"] += 1
                rig_rows.append({
                    "id": str(rig.pk),
                    "name": rig.name,
                    "serial_number": rig.serial_number,
                    "status": rig.status,
                    "algorithm": rig.algorithm,
                    "measured_hashrate_ths": str(rig.measured_hashrate_ths),
                    "telemetry_source": latest.source if latest else "",
                    "telemetry_recorded_at": latest.recorded_at.isoformat() if latest else None,
                    "real_telemetry_fresh": real_fresh,
                    "collector_status": rig.last_collector_status or "unknown",
                    "collector_at": rig.last_collector_at.isoformat() if rig.last_collector_at else None,
                    "collector_error": rig.last_collector_error if collector_error else "",
                    "active_maintenance": bool(rig.active_health_maintenance),
                })

            active_windows = facility.active_health_maintenance
            facility_rows.append({
                "id": str(facility.pk),
                "code": facility.code,
                "name": facility.name,
                "country": facility.country,
                "status": facility.status,
                "counts": counts,
                "active_maintenance_windows": len(active_windows),
                "rigs": rig_rows,
            })
            for key, value in counts.items():
                totals["rigs" if key == "total" else key] += value
            totals["active_maintenance_windows"] += len(active_windows)

        return Response({
            "generated_at": now.isoformat(),
            "telemetry_freshness_minutes": 15,
            "totals": totals,
            "facilities": facility_rows,
        })


class CpanelRigsView(CpanelAPIView):
    """Staff fleet rig administration. Lists physical rigs with their simulated
    operating state and latest telemetry."""

    permission_classes = (IsStaff,)

    @extend_schema(
        summary="List fleet rigs",
        description="Filter by status, facility, algorithm or search by name/serial.",
        responses={200: CpanelRigSerializer(many=True)},
    )
    def get(self, request):
        qs = (
            MiningRig.objects.select_related("facility")
            .prefetch_related("allocated_miners")
            .all()
            .order_by("facility__code", "name")
        )
        status_filter = request.query_params.get("status", "").strip()
        if status_filter:
            qs = qs.filter(status=status_filter)
        facility_filter = request.query_params.get("facility", "").strip()
        if facility_filter:
            qs = qs.filter(facility__code__iexact=facility_filter)
        algorithm_filter = request.query_params.get("algorithm", "").strip()
        if algorithm_filter:
            qs = qs.filter(algorithm__iexact=algorithm_filter)
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(name__icontains=search) | qs.filter(serial_number__icontains=search)

        return Response(CpanelRigSerializer(qs, many=True).data)


class CpanelPhysicalAllocationLedgerView(CpanelAPIView):
    """Read-only, filterable ledger of reserved, active and released rig capacity."""

    permission_classes = (IsStaff,)

    @extend_schema(
        summary="List physical rig capacity allocations",
        parameters=[
            OpenApiParameter(name="status", type=OpenApiTypes.STR, required=False),
            OpenApiParameter(name="rig_id", type=OpenApiTypes.UUID, required=False),
            OpenApiParameter(name="miner_id", type=OpenApiTypes.UUID, required=False),
            OpenApiParameter(name="search", type=OpenApiTypes.STR, required=False),
        ],
        responses={200: CpanelPhysicalAllocationLedgerItemSerializer(many=True)},
    )
    def get(self, request):
        queryset = (
            MinerRigAllocation.objects.select_related(
                "rig__facility", "miner__user", "order"
            )
            .all()
            .order_by("-created_at", "-pk")
        )

        status_filter = request.query_params.get("status", "").strip().lower()
        valid_statuses = {value for value, _label in MinerRigAllocationStatus.choices}
        if status_filter:
            if status_filter not in valid_statuses:
                return Response(
                    {"detail": "Invalid allocation status."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(status=status_filter)

        rig_id = request.query_params.get("rig_id", "").strip()
        if rig_id:
            queryset = queryset.filter(rig_id=rig_id)

        miner_id = request.query_params.get("miner_id", "").strip()
        if miner_id:
            queryset = queryset.filter(miner_id=miner_id)

        search = request.query_params.get("search", "").strip()
        if search:
            queryset = queryset.filter(
                Q(rig__name__icontains=search)
                | Q(rig__serial_number__icontains=search)
                | Q(rig__facility__code__icontains=search)
                | Q(rig__facility__name__icontains=search)
                | Q(miner__name__icontains=search)
                | Q(miner__user__email__icontains=search)
            )

        paginator = CpanelPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        payload = [
            {
                "id": row.pk,
                "rig_id": row.rig_id,
                "rig_name": row.rig.name,
                "rig_serial_number": row.rig.serial_number,
                "facility_code": row.rig.facility.code,
                "facility_name": row.rig.facility.name,
                "facility_country": row.rig.facility.country,
                "miner_id": row.miner_id,
                "miner_name": row.miner.name if row.miner_id else "",
                "user_email": row.miner.user.email if row.miner_id else None,
                "order_id": row.order_id,
                "unit_index": row.unit_index,
                "hashrate_ths": row.reserved_hashrate_ths,
                "status": row.status,
                "reserved_until": row.reserved_until,
                "activated_at": row.activated_at,
                "released_at": row.released_at,
                "release_reason": row.release_reason,
                "created_at": row.created_at,
            }
            for row in page
        ]
        serializer = CpanelPhysicalAllocationLedgerItemSerializer(data=payload, many=True)
        serializer.is_valid(raise_exception=True)
        return paginator.get_paginated_response(serializer.data)


class CpanelRigDetailView(CpanelAPIView):
    """Staff rig detail and operating controls.

    GET    /backoffice/cpanel/rigs/<pk>/      - rig state + latest telemetry
    PATCH  /backoffice/cpanel/rigs/<pk>/      - update operating controls
    POST   /backoffice/cpanel/rigs/<pk>/fault/ - inject or clear a fault
    """

    permission_classes = (IsStaff,)

    @extend_schema(
        summary="Rig detail",
        responses={200: CpanelRigSerializer},
    )
    def get(self, request, pk):
        rig = self._get_rig(pk)
        return Response(CpanelRigSerializer(rig).data)

    @extend_schema(
        summary="Update rig operating controls",
        request=CpanelRigControlSerializer,
        responses={200: CpanelRigSerializer},
    )
    @transaction.atomic
    def patch(self, request, pk):
        rig = self._get_rig(pk)
        serializer = CpanelRigControlSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data.pop("reason")

        before = _rig_audit_state(rig)
        update_fields = []
        for field, value in serializer.validated_data.items():
            setattr(rig, field, value)
            update_fields.append(field)
        if not update_fields:
            return Response(
                {"error": {"code": "no_changes", "message": "No operating controls were changed.", "details": {}}},
                status=400,
            )
        rig.save(update_fields=[*sorted(set(update_fields)), "updated_at"])

        # Record an event on each allocated miner's timeline so the change is
        # attributable when a customer asks why earnings moved.
        _record_rig_miner_events(
            rig,
            description=f"Rig {rig.name} operating controls updated by staff.",
            data={
                "rig_id": str(rig.pk),
                "rig_name": rig.name,
                "changed": sorted(set(update_fields)),
                "facility": rig.facility.code if rig.facility_id else None,
            },
            actor=request.user,
        )

        audit(
            request,
            category=StaffActionCategory.FLEET,
            action="rig.controls_update",
            description=f"Updated operating controls for rig {rig.name}.",
            target_model="fleet.MiningRig",
            target_id=rig.pk,
            before=before,
            after=_rig_audit_state(rig),
            reason=reason,
        )
        return Response(CpanelRigSerializer(rig).data)

    @extend_schema(
        summary="Inject or clear a rig fault",
        request=CpanelRigFaultSerializer,
        responses={200: CpanelRigSerializer},
    )
    @transaction.atomic
    def post(self, request, pk):
        rig = self._get_rig(pk)
        serializer = CpanelRigFaultSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data.pop("reason")
        before = _rig_audit_state(rig)

        fault_state = serializer.validated_data.get("fault_state", "none")
        fault_board = serializer.validated_data.get("fault_board")
        fault_details = serializer.validated_data.get("fault_details", "")

        if fault_state == "none":
            rig.fault_state = "none"
            rig.fault_board = None
            rig.fault_injected_at = None
            rig.fault_details = ""
            action_desc = f"Cleared fault on rig {rig.name}."
            action = "rig.fault_clear"
        else:
            rig.fault_state = fault_state
            rig.fault_board = fault_board if fault_state == "board" else None
            rig.fault_injected_at = timezone.now()
            rig.fault_details = fault_details or f"Injected {fault_state} fault."
            action_desc = f"Injected {fault_state} fault on rig {rig.name} (board {fault_board})."
            action = "rig.fault_inject"

        rig.save(update_fields=["fault_state", "fault_board", "fault_injected_at", "fault_details", "updated_at"])

        _record_rig_miner_events(
            rig,
            description=action_desc,
            data={
                "rig_id": str(rig.pk),
                "rig_name": rig.name,
                "fault_state": rig.fault_state,
                "fault_board": rig.fault_board,
                "facility": rig.facility.code if rig.facility_id else None,
            },
            actor=request.user,
        )

        audit(
            request,
            category=StaffActionCategory.FLEET,
            action=action,
            description=action_desc,
            target_model="fleet.MiningRig",
            target_id=rig.pk,
            before=before,
            after=_rig_audit_state(rig),
            reason=reason,
        )
        return Response(CpanelRigSerializer(rig).data)

    def _get_rig(self, pk):
        from django.shortcuts import get_object_or_404

        return get_object_or_404(MiningRig.objects.select_related("facility"), pk=pk)


class CpanelWithdrawalsView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request):
        qs = (
            Withdrawal.objects.select_related("user", "asset", "approved_by", "second_approved_by")
            .all()
            .order_by("-requested_at")
        )
        status_filter = request.query_params.get("status", "").strip()
        if status_filter:
            qs = qs.filter(status=status_filter)
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(user__email__icontains=search)
        paginator = CpanelPagination()
        page = paginator.paginate_queryset(qs, request)
        rows = [{
            "id": str(row.pk), "user_email": row.user.email,
            "asset": row.asset.symbol, "amount": row.amount,
            "status": row.status, "destination_address": row.destination_address,
            "eur_value": row.eur_value,
            "requires_manual_approval": row.requires_manual_approval,
            "risk_flags": row.risk_flags,
            "risk_score": row.risk_score,
            "approved_by": row.approved_by.email if row.approved_by_id else None,
            "approved_at": row.approved_at,
            "second_approved_by": row.second_approved_by.email if row.second_approved_by_id else None,
            "second_approved_at": row.second_approved_at,
            "requested_at": row.requested_at,
        } for row in page]
        return paginator.get_paginated_response(rows)


class CpanelWithdrawalInspectionView(CpanelAPIView):
    """Full evidence pack for one withdrawal before a human decision."""

    permission_classes = (IsComplianceReviewer,)

    def get(self, request, withdrawal_id):
        if (denied := _mfa_required_response(request)) is not None:
            return denied
        from apps.accounts.models import SecurityEvent
        from apps.accrual.models import AccrualStatus, UserAccrual
        from apps.ledger.models import Account
        from apps.wallets.models import Deposit, TravelRuleRecord, WithdrawalAddress

        withdrawal = (
            Withdrawal.objects.select_related(
                "user", "asset", "wallet", "ledger_entry", "settlement_entry", "approved_by", "second_approved_by"
            )
            .filter(pk=withdrawal_id)
            .first()
        )
        if withdrawal is None:
            return Response({"error": {"code": "not_found", "message": "Withdrawal not found.", "details": {}}}, status=404)

        user = withdrawal.user
        accounts = list(
            Account.objects.filter(owner_user=user)
            .select_related("asset")
            .order_by("asset__sort_order", "asset__slug")
        )
        deposits = list(
            Deposit.objects.filter(user=user)
            .select_related("asset")
            .order_by("-first_seen_at")[:10]
        )
        credited_deposits = Deposit.objects.filter(user=user, status="credited")
        deposit_eur_total = sum((Decimal(row.eur_value_at_credit or 0) for row in credited_deposits), Decimal("0"))
        accruals = list(
            UserAccrual.objects.filter(user=user)
            .select_related("asset", "epoch")
            .order_by("-created_at")[:10]
        )
        accrual_total = sum((Decimal(row.net_amount or 0) for row in accruals), Decimal("0"))
        recent_accrual_eur_total = sum((Decimal(row.eur_value or 0) for row in accruals), Decimal("0"))
        accrual_eur_total = sum(
            (
                Decimal(value or 0)
                for value in UserAccrual.objects.filter(
                    user=user, status=AccrualStatus.POSTED
                ).values_list("eur_value", flat=True)
            ),
            Decimal("0"),
        )
        travel_rule = TravelRuleRecord.objects.filter(withdrawal=withdrawal).first()
        address_row = WithdrawalAddress.objects.filter(user=user, asset=withdrawal.asset, address=withdrawal.destination_address).first()
        kyc_case = (
            VerificationCase.objects.filter(user=user).order_by("-created_at").first()
        )
        security_events = list(
            SecurityEvent.objects.filter(user=user).order_by("-created_at").values(
                "event_type", "severity", "description", "created_at"
            )[:10]
        )

        available_balance = sum(
            (Decimal(account.balance_cached) for account in accounts if account.asset_id == withdrawal.asset_id),
            Decimal("0"),
        )
        withdrawal_eur = max(Decimal(withdrawal.eur_value or 0), Decimal("0"))
        combined_eur = deposit_eur_total + accrual_eur_total

        def coverage_pct(value: Decimal) -> str:
            if withdrawal_eur <= 0:
                return "0.00"
            return str((value / withdrawal_eur * 100).quantize(Decimal("0.01")))

        checks = {
            "pending_approval": withdrawal.status == WithdrawalStatus.PENDING_APPROVAL,
            "withdrawal_has_eur_value": withdrawal_eur > 0,
            "address_in_book": address_row is not None and address_row.is_whitelisted,
            "address_cooled_down": bool(
                address_row and (address_row.cooldown_until is None or address_row.cooldown_until <= timezone.now())
            ),
            "travel_rule_recorded": (not withdrawal.travel_rule_required) or travel_rule is not None,
            "mfa_verified": withdrawal.mfa_verified_at is not None or not user.mfa_required,
            "withdrawal_lock_clear": not user.withdrawal_lock_until or user.withdrawal_lock_until <= timezone.now(),
            "balance_covers_request": available_balance >= Decimal(withdrawal.total_debited or 0),
            "deposits_cover_eur_value": deposit_eur_total >= withdrawal_eur,
            "earnings_support_eur_value": combined_eur >= withdrawal_eur,
            # A withdrawal is only reviewable when the request can be tied back
            # to real money that entered the account or was earned by a rig. A
            # zero EUR value means the price feed failed, not that it is free.
            "no_review_flags": not withdrawal.requires_manual_approval or withdrawal.status == WithdrawalStatus.PENDING_APPROVAL,
        }

        return Response({
            "withdrawal": {
                "id": str(withdrawal.pk),
                "user_email": user.email,
                "asset": withdrawal.asset.symbol,
                "amount": str(withdrawal.amount),
                "network_fee": str(withdrawal.network_fee),
                "platform_fee": str(withdrawal.platform_fee),
                "total_debited": str(withdrawal.total_debited),
                "eur_value": str(withdrawal.eur_value),
                "status": withdrawal.status,
                "destination_address": withdrawal.destination_address,
                "address_type": withdrawal.address_type,
                "requested_at": withdrawal.requested_at,
                "requested_ip": withdrawal.requested_ip,
                "approved_by": withdrawal.approved_by.email if withdrawal.approved_by_id else None,
                "approved_at": withdrawal.approved_at,
                "second_approved_by": withdrawal.second_approved_by.email if withdrawal.second_approved_by_id else None,
                "second_approved_at": withdrawal.second_approved_at,
                "requires_manual_approval": withdrawal.requires_manual_approval,
                "risk_flags": withdrawal.risk_flags,
                "risk_score": withdrawal.risk_score,
                "travel_rule_required": withdrawal.travel_rule_required,
                "kyc_tier_at_request": withdrawal.kyc_tier_at_request,
                "notes": withdrawal.notes,
                "has_hold_entry": withdrawal.ledger_entry_id is not None,
                "has_settlement_entry": withdrawal.settlement_entry_id is not None,
            },
            "customer": {
                "id": str(user.pk),
                "email": user.email,
                "status": user.status,
                "kyc_tier": user.kyc_tier,
                "mfa_enabled": user.mfa_enabled,
                "mfa_required": user.mfa_required,
                "risk_score": user.risk_score,
                "withdrawal_lock_until": user.withdrawal_lock_until,
                "created_at": user.created_at,
                "last_login": user.last_login,
            },
            "kyc": {
                "case_id": str(kyc_case.pk) if kyc_case else None,
                "tier": kyc_case.tier if kyc_case else None,
                "status": kyc_case.status if kyc_case else None,
                "risk_level": kyc_case.risk_level if kyc_case else None,
                "is_pep": kyc_case.is_pep if kyc_case else None,
                "edd_required": kyc_case.edd_required if kyc_case else None,
                "decided_at": kyc_case.decided_at if kyc_case else None,
            },
            "balances": [
                {
                    "asset": account.asset.symbol if account.asset_id else None,
                    "account_type": account.account_type,
                    "available": str(account.balance_cached),
                }
                for account in accounts
            ],
            "deposits": {
                "credited_eur_total": str(deposit_eur_total.quantize(Decimal("0.00000001"))),
                "recent": [
                    {
                        "id": str(row.pk),
                        "asset": row.asset.symbol,
                        "amount": str(row.amount),
                        "status": row.status,
                        "confirmations": f"{row.confirmations}/{row.confirmations_required}",
                        "eur_value_at_credit": str(row.eur_value_at_credit),
                        "first_seen_at": row.first_seen_at,
                        "credited_at": row.credited_at,
                        "swept_at": row.swept_at,
                        "requires_review": row.requires_review,
                        "risk_flags": row.risk_flags,
                    }
                    for row in deposits
                ],
            },
            "funding": {
                "withdrawal_eur": str(withdrawal_eur.quantize(Decimal("0.00000001"))),
                "credited_deposits_eur": str(deposit_eur_total.quantize(Decimal("0.00000001"))),
                "posted_mining_eur": str(accrual_eur_total.quantize(Decimal("0.00000001"))),
                "combined_eur": str(combined_eur.quantize(Decimal("0.00000001"))),
                "deposit_coverage_pct": coverage_pct(deposit_eur_total),
                "mining_coverage_pct": coverage_pct(accrual_eur_total),
                "combined_coverage_pct": coverage_pct(combined_eur),
            },
            "earnings": {
                "recent_net_total": str(accrual_total),
                "recent_net_eur_total": str(recent_accrual_eur_total.quantize(Decimal("0.00000001"))),
                "lifetime_posted_eur_total": str(accrual_eur_total.quantize(Decimal("0.00000001"))),
                "recent": [
                    {
                        "id": str(row.pk),
                        "epoch_id": str(row.epoch_id),
                        "asset": row.asset.symbol,
                        "net_amount": str(row.net_amount),
                        "status": row.status,
                        "posted_at": row.posted_at,
                        "hashrate_share": str(row.hashrate_share),
                    }
                    for row in accruals
                ],
            },
            "travel_rule": (
                {
                    "id": str(travel_rule.pk),
                    "originator_name": travel_rule.originator_name,
                    "originator_country": travel_rule.originator_country,
                    "beneficiary_name": travel_rule.beneficiary_name,
                    "beneficiary_account": travel_rule.beneficiary_account,
                    "beneficiary_country": travel_rule.beneficiary_country,
                    "beneficiary_is_self_hosted": travel_rule.beneficiary_is_self_hosted,
                    "beneficiary_vasp_name": travel_rule.beneficiary_vasp_name,
                    "transmission_status": travel_rule.transmission_status,
                }
                if travel_rule
                else None
            ),
            "security_events": [
                {**row, "created_at": row["created_at"].isoformat()}
                for row in security_events
            ],
            "checks": checks,
            "all_checks_pass": all(checks.values()),
        })


class CpanelWithdrawalDecisionView(CpanelAPIView):
    """Approve and submit, or reject and release. Every decision is audited."""

    permission_classes = (IsComplianceReviewer,)

    def post(self, request, withdrawal_id, decision):
        from apps.wallets.services import approve_withdrawal, reject_withdrawal

        if decision not in ("approve", "reject"):
            return Response({"error": {"code": "invalid_decision", "message": "Decision must be approve or reject.", "details": {}}}, status=400)
        serializer = WithdrawalDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data["reason"]

        withdrawal = Withdrawal.objects.select_related("user", "asset").filter(pk=withdrawal_id).first()
        if withdrawal is None:
            return Response({"error": {"code": "not_found", "message": "Withdrawal not found.", "details": {}}}, status=404)

        before = {
            "status": withdrawal.status,
            "approved_by": withdrawal.approved_by_id and str(withdrawal.approved_by_id),
            "second_approved_by": withdrawal.second_approved_by_id and str(withdrawal.second_approved_by_id),
        }
        if decision == "approve":
            # A second distinct approver is required; the service raises a
            # domain error (409) when the same person approves twice.
            withdrawal, submitted = approve_withdrawal(withdrawal, request.user)
            action = "withdrawal.approve" if submitted else "withdrawal.first_approval"
        else:
            withdrawal = reject_withdrawal(withdrawal, request.user, reason)
            action = "withdrawal.reject"

        audit(
            request,
            category=StaffActionCategory.CUSTODY,
            action=action,
            target_model="wallets.Withdrawal",
            target_id=withdrawal.pk,
            target_user=withdrawal.user,
            before=before,
            after={
                "status": withdrawal.status,
                "approved_by": withdrawal.approved_by_id and str(withdrawal.approved_by_id),
                "second_approved_by": withdrawal.second_approved_by_id and str(withdrawal.second_approved_by_id),
            },
            reason=reason,
        )
        return Response({
            "id": str(withdrawal.pk),
            "status": withdrawal.status,
            "requires_second_approval": withdrawal.status == WithdrawalStatus.PENDING_APPROVAL,
            "tx_hash": withdrawal.tx_hash,
            "provider_withdrawal_id": str(withdrawal.fystack_withdrawal_id or ""),
            "reversal_entry_id": str(withdrawal.reversal_entry_id or ""),
            "notes": withdrawal.notes,
        })


class CpanelKycView(CpanelAPIView):
    permission_classes = (IsComplianceReviewer,)

    def get(self, request):
        qs = VerificationCase.objects.select_related("user", "assigned_to").all().order_by("-submitted_at", "-created_at")
        status_filter = request.query_params.get("status", "")
        if status_filter:
            qs = qs.filter(status=status_filter)
        risk_level_filter = request.query_params.get("risk_level", "").strip()
        if risk_level_filter:
            qs = qs.filter(risk_level=risk_level_filter)
        if request.query_params.get("overdue", "") == "true":
            # Canonical VerificationCase.is_overdue: review_due_at < now on an
            # open case (is_open includes draft; see VerificationCase.is_open).
            qs = qs.filter(
                status__in=("draft", "submitted", "in_review", "info_requested"),
                review_due_at__isnull=False,
                review_due_at__lt=timezone.now(),
            )
        paginator = CpanelPagination()
        page = paginator.paginate_queryset(qs, request)
        rows = [{
            "id": str(row.pk), "user_email": row.user.email, "tier": row.tier,
            "status": row.status, "risk_level": row.risk_level,
            "risk_score": row.risk_score, "submitted_at": row.submitted_at,
            "is_overdue": row.is_overdue, "is_pep": row.is_pep,
            "edd_required": row.edd_required,
        } for row in page]
        return paginator.get_paginated_response(rows)


class CpanelKycDecisionView(CpanelAPIView):
    permission_classes = (IsComplianceReviewer,)

    @transaction.atomic
    def post(self, request, case_id, decision):
        if decision not in ("approve", "reject", "assign", "escalate"):
            return Response({"error": {"code": "invalid_decision", "message": "Invalid KYC decision.", "details": {}}}, status=400)
        serializer = KycDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        case = VerificationCase.objects.select_for_update().select_related("user").filter(pk=case_id).first()
        if case is None:
            return Response({"error": {"code": "not_found", "message": "KYC case not found.", "details": {}}}, status=404)

        before = {"status": case.status, "risk_level": case.risk_level, "edd_required": case.edd_required}
        reason = serializer.validated_data.get("reason", "")
        try:
            if decision == "assign":
                kyc_services.assign_case(case, request.user)
            elif decision == "escalate":
                kyc_services.escalate_case(case, request.user, reason)
            elif decision == "approve":
                edd_approver = None
                if case.is_pep or case.edd_required:
                    is_senior = request.user.is_superuser or request.user.groups.filter(name="senior_compliance").exists()
                    if not is_senior:
                        return Response(
                            {
                                "error": {
                                    "code": "senior_approval_required",
                                    "message": "PEP and EDD cases require a senior compliance approver.",
                                    "details": {},
                                }
                            },
                            status=status.HTTP_403_FORBIDDEN,
                        )
                    edd_approver = request.user
                kyc_services.approve_case(
                    case,
                    request.user,
                    risk_level=serializer.validated_data.get("risk_level", "low"),
                    comment=reason,
                    edd_approver=edd_approver,
                )
            else:
                kyc_services.reject_case(
                    case,
                    request.user,
                    code=serializer.validated_data.get("code", "reviewer_decision"),
                    reason=reason or "Rejected by reviewer",
                    comment=reason,
                )
        except kyc_services.CaseError as exc:
            return Response({"error": {"code": "kyc_decision_failed", "message": str(exc), "details": {}}}, status=409)

        audit(
            request,
            category=StaffActionCategory.COMPLIANCE,
            action=f"kyc.{decision}",
            target_model="kyc.VerificationCase",
            target_id=case.pk,
            target_user=case.user,
            before=before,
            after={"status": case.status, "risk_level": case.risk_level, "edd_required": case.edd_required},
            reason=reason,
        )
        return Response({"id": str(case.pk), "status": case.status})


class CpanelKycDocumentView(CpanelAPIView):
    permission_classes = (IsComplianceReviewer,)

    def get(self, request, case_id):
        case = VerificationCase.objects.filter(pk=case_id).first()
        if case is None:
            return Response({"error": {"code": "not_found", "message": "KYC case not found.", "details": {}}}, status=404)
        from apps.kyc.models import IdentityDocument

        rows = []
        for row in IdentityDocument.objects.filter(case=case).order_by("-created_at"):
            # Never return a media URL: KYC bytes must not be publicly routable.
            file_path = f"/api/v1/backoffice/cpanel/kyc/documents/{row.pk}/file/" if row.front_image else None
            rows.append({
                "id": str(row.pk), "document_type": row.document_type,
                "status": row.status, "issuing_country": row.issuing_country,
                "full_name_on_document": row.full_name_on_document,
                "expiry_date": row.expiry_date, "rejection_reason": row.rejection_reason,
                "image_url": file_path,
            })
        return Response({"results": rows})


class CpanelKycDocumentFileView(CpanelAPIView):
    """Stream one KYC document to an authorised reviewer, and audit the read."""

    permission_classes = (IsComplianceReviewer,)

    def get(self, request, document_id):
        if (denied := _mfa_required_response(request)) is not None:
            return denied
        import mimetypes

        from django.http import FileResponse

        from apps.kyc.models import IdentityDocument

        document = IdentityDocument.objects.filter(pk=document_id).first()
        if document is None or not document.front_image:
            return Response({"error": {"code": "not_found", "message": "Document file not found.", "details": {}}}, status=404)

        try:
            handle = document.front_image.open("rb")
        except (FileNotFoundError, OSError):
            return Response({"error": {"code": "not_found", "message": "Document file is unavailable.", "details": {}}}, status=404)

        audit(
            request,
            category=StaffActionCategory.COMPLIANCE,
            action="kyc.document.view",
            target_model="kyc.IdentityDocument",
            target_id=document.pk,
            target_user=document.user,
            after={"document_type": document.document_type, "storage": document.storage_class},
        )
        filename = f"kyc-{document.pk}-{document.document_type}"
        content_type = mimetypes.guess_type(filename)[0] or document.mime_type or "application/octet-stream"
        response = FileResponse(handle, content_type=content_type)
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class CpanelKycDocumentDecisionView(CpanelAPIView):
    permission_classes = (IsComplianceReviewer,)

    @transaction.atomic
    def post(self, request, document_id, decision):
        if decision not in ("accept", "reject"):
            return Response({"error": {"code": "invalid_decision", "message": "Decision must be accept or reject.", "details": {}}}, status=400)
        from apps.kyc.models import IdentityDocument

        document = IdentityDocument.objects.select_for_update().select_related("case", "user").filter(pk=document_id).first()
        if document is None:
            return Response({"error": {"code": "not_found", "message": "Document not found.", "details": {}}}, status=404)
        from .serializers import KycDocumentDecisionSerializer
        serializer = KycDocumentDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data.get("reason", "")
        before = {"status": document.status, "rejection_reason": document.rejection_reason}

        if decision == "accept":
            kyc_services.accept_document(document, request.user)
        else:
            if not reason:
                return Response({"error": {"code": "reason_required", "message": "A rejection reason is required.", "details": {}}}, status=400)
            kyc_services.reject_document(document, request.user, reason)

        audit(
            request,
            category=StaffActionCategory.COMPLIANCE,
            action=f"kyc.document.{decision}",
            target_model="kyc.IdentityDocument",
            target_id=document.pk,
            target_user=document.user,
            before=before,
            after={"status": document.status, "rejection_reason": document.rejection_reason},
            reason=reason,
        )
        return Response({"id": str(document.pk), "status": document.status})


def _is_hex64(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdefABCDEF" for c in value)


def _is_uuid(value: str) -> bool:
    import uuid

    try:
        uuid.UUID(value)
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _validate_setting_value(key: str, value: str) -> str | None:
    """Guardrails for the wired runtime keys; returns an error message or None."""
    cleaned = (value or "").strip()
    if key == "travel_rule_threshold_eur":
        try:
            parsed = int(cleaned)
        except (TypeError, ValueError):
            return "Travel-rule threshold must be an integer EUR amount."
        if parsed < 0:
            return "Travel-rule threshold cannot be negative."
    elif key == "email.backend":
        allowed = {"", "console", "smtp", "locmem", "dummy", "filebased"}
        if cleaned not in allowed and not cleaned.startswith("django.core.mail.backends."):
            return "Email backend must be blank, console, smtp, locmem, dummy, filebased, or a django.core.mail.backends.* path."
    elif key == "email.from_address":
        if cleaned and "@" not in cleaned:
            return "Sender address must be an email address, or blank to use the server default."
    elif key == "sms.backend":
        allowed = {"", "console", "dummy", "unconfigured"}
        if cleaned not in allowed and not cleaned.startswith("apps.accounts.sms."):
            return "SMS backend must be blank, console, dummy, unconfigured, or an apps.accounts.sms.* path."
    return None


class CpanelSettingsView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request):
        rows = []
        for setting in PlatformSetting.objects.filter(is_active=True).order_by("category", "key"):
            rows.append({
                "key": setting.key, "category": setting.category,
                "value_type": setting.value_type, "value": "••••••" if setting.is_sensitive else setting.value,
                "is_sensitive": setting.is_sensitive,
                "description": setting.description,
                "requires_dual_authorisation": setting.requires_dual_authorisation,
                "pending_value": "••••••" if setting.is_sensitive and setting.pending_value else setting.pending_value,
                "version": setting.version,
            })
        return Response({"results": rows})



class CpanelSettingDetailView(CpanelAPIView):
    @extend_schema(request=SettingUpdateSerializer)
    @transaction.atomic
    def patch(self, request, key):
        if not request.user.is_superuser:
            return Response({"error": {"code": "superuser_required", "message": "Only superusers may change platform settings.", "details": {}}}, status=403)
        setting = PlatformSetting.objects.select_for_update().filter(key=key).first()
        if setting is None:
            return Response({"error": {"code": "not_found", "message": "Setting not found.", "details": {}}}, status=404)
        serializer = SettingUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        before = {"value": "••••••" if setting.is_sensitive else setting.value}
        value = serializer.validated_data["value"]
        reason = serializer.validated_data["reason"]
        invalid = _validate_setting_value(key, value)
        if invalid:
            return Response({"error": {"code": "invalid_setting_value", "message": invalid, "details": {}}}, status=400)
        if setting.requires_dual_authorisation:
            setting.pending_value = value
            setting.pending_requested_by = request.user
            setting.pending_requested_at = timezone.now()
            setting.pending_reason = reason
            setting.save(update_fields=["pending_value", "pending_requested_by", "pending_requested_at", "pending_reason", "updated_at"])
        else:
            setting.value = value
            setting.version += 1
            setting.last_changed_at = timezone.now()
            setting.last_changed_by = request.user
            setting.change_reason = reason
            setting.save(update_fields=["value", "version", "last_changed_at", "last_changed_by", "change_reason", "updated_at"])
        invalidate_platform_setting(key)
        audit(request, category=StaffActionCategory.CONFIG, action="setting.change", target_model="backoffice.PlatformSetting", target_id=setting.pk,
              before=before, after={"value": "••••••" if setting.is_sensitive else value, "pending": setting.requires_dual_authorisation}, reason=reason)
        return Response({"key": setting.key, "pending": setting.requires_dual_authorisation, "version": setting.version})


class CpanelSettingApprovalView(CpanelAPIView):
    """Second-person approval for a dual-authorisation setting change."""

    @transaction.atomic
    def post(self, request, key):
        from .serializers import SettingApprovalSerializer

        if not request.user.is_superuser:
            return Response({"error": {"code": "superuser_required", "message": "Only superusers may approve platform settings.", "details": {}}}, status=403)
        setting = PlatformSetting.objects.select_for_update().filter(key=key).first()
        if setting is None:
            return Response({"error": {"code": "not_found", "message": "Setting not found.", "details": {}}}, status=404)
        if not setting.has_pending_change:
            return Response({"error": {"code": "no_pending_change", "message": "There is no pending value to approve.", "details": {}}}, status=409)
        if setting.pending_requested_by_id == request.user.pk:
            return Response({"error": {"code": "second_approver_required", "message": "A different approver is required for this change.", "details": {}}}, status=409)

        serializer = SettingApprovalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        before = {
            "value": "••••••" if setting.is_sensitive else setting.value,
            "pending_value": "••••••" if setting.is_sensitive else setting.pending_value,
            "requested_by": setting.pending_requested_by_id and str(setting.pending_requested_by_id),
        }
        setting.apply_pending(request.user, serializer.validated_data["reason"])
        invalidate_platform_setting(key)
        audit(
            request,
            category=StaffActionCategory.CONFIG,
            action="setting.approve",
            target_model="backoffice.PlatformSetting",
            target_id=setting.pk,
            before=before,
            after={"value": "••••••" if setting.is_sensitive else setting.value, "version": setting.version},
            reason=serializer.validated_data["reason"],
        )
        return Response({"key": setting.key, "version": setting.version})


class CpanelAnnouncementsView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request):
        rows = [{"id": str(row.pk), "title": row.title, "body": row.body, "severity": row.severity, "audience": row.audience,
                 "is_published": row.is_published, "pinned": row.pinned,
                 "requires_acknowledgement": row.requires_acknowledgement,
                 "publish_from": row.publish_from,
                 "publish_until": row.publish_until} for row in PlatformAnnouncement.objects.all().order_by("-publish_from")]
        return Response({"results": rows})

    @extend_schema(request=AnnouncementSerializer)
    def post(self, request):
        serializer = AnnouncementSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        row = PlatformAnnouncement.objects.create(created_by=request.user, **serializer.validated_data)
        audit(request, category=StaffActionCategory.COMMERCE, action="announcement.create", target_model="backoffice.PlatformAnnouncement", target_id=row.pk,
              after={"title": row.title, "is_published": row.is_published})
        return Response({"id": str(row.pk), "title": row.title}, status=status.HTTP_201_CREATED)



class CpanelAnnouncementDetailView(CpanelAPIView):
    @extend_schema(request=AnnouncementSerializer)
    @transaction.atomic
    def patch(self, request, announcement_id=None):
        row = PlatformAnnouncement.objects.select_for_update().filter(pk=announcement_id).first()
        if row is None:
            return Response({"error": {"code": "not_found", "message": "Announcement not found.", "details": {}}}, status=404)
        serializer = AnnouncementSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        tracked_fields = (
            "title",
            "body",
            "severity",
            "audience",
            "publish_from",
            "publish_until",
            "is_published",
            "pinned",
            "requires_acknowledgement",
        )
        before = {field: getattr(row, field) for field in tracked_fields}
        # JSON audit state cannot hold datetimes directly.
        before = {key: (value.isoformat() if hasattr(value, "isoformat") else value) for key, value in before.items()}
        update_fields = []
        for field, value in serializer.validated_data.items():
            setattr(row, field, value)
            update_fields.append(field)
        if update_fields:
            row.save(update_fields=[*update_fields, "updated_at"])
        after = {field: getattr(row, field) for field in tracked_fields}
        after = {key: (value.isoformat() if hasattr(value, "isoformat") else value) for key, value in after.items()}
        audit(
            request,
            category=StaffActionCategory.COMMERCE,
            action="announcement.update",
            target_model="backoffice.PlatformAnnouncement",
            target_id=row.pk,
            before=before,
            after=after,
        )
        return Response({"id": str(row.pk), "title": row.title})

    @transaction.atomic
    def delete(self, request, announcement_id=None):
        """Archive rather than destroy: unpublish and unpin, keep the audit trail."""
        row = PlatformAnnouncement.objects.select_for_update().filter(pk=announcement_id).first()
        if row is None:
            return Response({"error": {"code": "not_found", "message": "Announcement not found.", "details": {}}}, status=404)
        before = {"is_published": row.is_published, "pinned": row.pinned}
        row.is_published = False
        row.pinned = False
        row.save(update_fields=["is_published", "pinned", "updated_at"])
        audit(
            request,
            category=StaffActionCategory.COMMERCE,
            action="announcement.archive",
            target_model="backoffice.PlatformAnnouncement",
            target_id=row.pk,
            before=before,
            after={"is_published": False, "pinned": False},
        )
        return Response({"id": str(row.pk), "archived": True, "is_published": False})


class CpanelAuditView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request):
        qs = StaffAction.objects.select_related("actor", "target_user").all().order_by("-performed_at")
        action_filter = request.query_params.get("action", "").strip()
        if action_filter:
            qs = qs.filter(action__icontains=action_filter)
        actor_filter = request.query_params.get("actor", "").strip()
        if actor_filter:
            qs = qs.filter(actor__email__icontains=actor_filter)
        category_filter = request.query_params.get("category", "").strip()
        if category_filter:
            qs = qs.filter(category=category_filter)
        # Invalid from/to values are ignored (see _parse_iso_datetime).
        from_value = request.query_params.get("from", "").strip()
        if from_value:
            parsed_from = _parse_iso_datetime(from_value)
            if parsed_from is not None:
                qs = qs.filter(performed_at__gte=parsed_from)
        to_value = request.query_params.get("to", "").strip()
        if to_value:
            parsed_to = _parse_iso_datetime(to_value)
            if parsed_to is not None:
                qs = qs.filter(performed_at__lte=parsed_to)
        paginator = CpanelPagination()
        page = paginator.paginate_queryset(qs, request)
        rows = [{"id": str(row.pk), "performed_at": row.performed_at, "actor": row.actor.email,
                 "category": row.category, "action": row.action, "description": row.description,
                 "target_model": row.target_model, "target_id": row.target_id,
                 "reason": row.reason, "eur_impact": row.eur_impact,
                 "before_state": row.before_state, "after_state": row.after_state} for row in page]
        return paginator.get_paginated_response(rows)


class CpanelStaffMfaView(CpanelAPIView):
    permission_classes = (IsStaff,)
    # This endpoint is the bootstrap surface: staff must be able to read their
    # MFA state (and complete enrolment via /auth/mfa/*) before mutations pass.
    allow_without_mfa = True

    def get(self, request):
        user = request.user
        return Response({
            "mfa_enabled": user.mfa_enabled,
            "mfa_required": user.mfa_required,
            "confirmed_devices": user.totp_devices.filter(confirmed_at__isnull=False).count(),
        })


class CpanelStaffRolesView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def patch(self, request, user_id):
        if not request.user.is_superuser:
            return Response({"error": {"code": "superuser_required", "message": "Only superusers may change staff roles.", "details": {}}}, status=403)
        target = User.objects.filter(pk=user_id).first()
        if target is None:
            return Response({"error": {"code": "not_found", "message": "User not found.", "details": {}}}, status=404)

        from django.contrib.auth.models import Group

        from .serializers import StaffRoleSerializer

        serializer = StaffRoleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        before = {"is_staff": target.is_staff, "is_superuser": target.is_superuser, "groups": list(target.groups.values_list("name", flat=True))}

        removing_staff = serializer.validated_data.get("is_staff") is False
        removing_superuser = serializer.validated_data.get("is_superuser") is False
        if target.pk == request.user.pk and (removing_staff or removing_superuser):
            return Response(
                {"error": {"code": "self_demotion_forbidden", "message": "You cannot remove your own staff or superuser access.", "details": {}}},
                status=status.HTTP_409_CONFLICT,
            )
        if (removing_staff or removing_superuser) and target.is_superuser:
            other_superusers = User.objects.filter(is_superuser=True, is_active=True).exclude(pk=target.pk).exists()
            if not other_superusers:
                return Response(
                    {"error": {"code": "last_superuser_forbidden", "message": "The platform must retain at least one active superuser.", "details": {}}},
                    status=status.HTTP_409_CONFLICT,
                )

        if "is_staff" in serializer.validated_data:
            target.is_staff = serializer.validated_data["is_staff"]
        if "is_superuser" in serializer.validated_data:
            target.is_superuser = serializer.validated_data["is_superuser"]
        target.save(update_fields=["is_staff", "is_superuser", "updated_at"])

        group_name = serializer.validated_data.get("group", "")
        if group_name:
            group, _created = Group.objects.get_or_create(name=group_name)
            if serializer.validated_data.get("remove_group", False):
                target.groups.remove(group)
            else:
                target.groups.add(group)

        after = {"is_staff": target.is_staff, "is_superuser": target.is_superuser, "groups": list(target.groups.values_list("name", flat=True))}
        audit(
            request,
            category=StaffActionCategory.SECURITY,
            action="staff.role_change",
            target_model="accounts.User",
            target_id=target.pk,
            target_user=target,
            before=before,
            after=after,
            reason=serializer.validated_data["reason"],
        )
        return Response(after)


class CpanelConfigView(CpanelAPIView):
    """Non-secret provider/email/API configuration status for the control panel."""
    permission_classes = (IsStaff,)

    def get(self, request):
        if not request.user.is_superuser:
            return Response({"error": {"code": "superuser_required", "message": "Only superusers may view provider configuration.", "details": {}}}, status=403)
        return Response({
            "email": {
                "backend": effective_email_backend(),
                "from": effective_from_email(),
                "configured": effective_email_backend() not in (
                    "django.core.mail.backends.console.EmailBackend",
                    "django.core.mail.backends.dummy.EmailBackend",
                    "django.core.mail.backends.locmem.EmailBackend",
                ),
            },
            "sms": {
                "backend": effective_backend_name(),
                "sender": effective_sender_id(),
                "configured": get_backend().is_configured(),
            },
            "custody": {
                "base_url": effective_fystack_config()["BASE_URL"],
                "api_key_configured": bool(effective_fystack_config()["API_KEY"]),
                "api_secret_configured": bool(effective_fystack_config()["API_SECRET"]),
                "webhook_key_configured": bool(effective_fystack_config()["WEBHOOK_PUBLIC_KEY"]),
                "treasury_wallet_configured": bool(effective_fystack_config().get("TREASURY_WALLET_ID")),
                "sweep_task_configured": bool(effective_fystack_config().get("SWEEP_TASK_ID")),
            },
            "field_encryption": {"configured": bool(settings.FIELD_ENCRYPTION_KEY)},
            "media": {"root": str(settings.MEDIA_ROOT), "url": settings.MEDIA_URL},
        })


def _superuser_required(request):
    if not request.user.is_superuser:
        return Response({"error": {"code": "superuser_required", "message": "Only superusers may send test messages.", "details": {}}}, status=403)
    return None


class CpanelEmailTestView(CpanelAPIView):
    """Send one test email through the *effective* mail configuration.

    Superuser + staff MFA (POST) + recorded reason. This is the button that
    proves the panel-managed backend/sender actually deliver.
    """

    permission_classes = (IsStaff,)

    def post(self, request):
        if (denied := _superuser_required(request)) is not None:
            return denied
        serializer = EmailTestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        to = serializer.validated_data["to"]
        reason = serializer.validated_data["reason"]
        backend = effective_email_backend()
        try:
            sent = send_panel_mail(
                subject=f"Configuration test - {settings.PAGE_TITLE}",
                message="This is a CryptoMine control-panel mail test. If you can read this, the effective mail configuration delivers.",
                recipient_list=[to],
            )
        except Exception:  # noqa: BLE001 - provider errors surface as a clean 502, never a traceback
            return Response({"error": {"code": "provider_error", "message": "The mail backend failed to send. Check the effective backend in the config panel.", "details": {}}}, status=502)
        audit(
            request,
            category=StaffActionCategory.CONFIG,
            action="email.test",
            target_model="mail",
            target_id="",
            after={"to": to, "backend": backend, "sent": sent},
            reason=reason,
        )
        return Response({"sent": bool(sent), "backend": backend, "to": to})


class CpanelSmsTestView(CpanelAPIView):
    """Send one test SMS through the *effective* SMS configuration."""

    permission_classes = (IsStaff,)

    def post(self, request):
        if (denied := _superuser_required(request)) is not None:
            return denied
        serializer = SmsTestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        phone = serializer.validated_data["phone"].strip()
        reason = serializer.validated_data["reason"]
        from apps.common.validators import validate_e164_phone

        try:
            validate_e164_phone(phone)
        except Exception:
            return Response({"error": {"code": "invalid_phone", "message": "Phone must be in E.164 format, e.g. +353851234567.", "details": {}}}, status=400)
        backend = effective_backend_name()
        try:
            result = send_sms(phone, f"{effective_sender_id()}: CryptoMine configuration test. If you can read this, SMS delivery works.")
        except Exception:  # noqa: BLE001
            return Response({"error": {"code": "provider_error", "message": "The SMS backend failed to send. Check the effective backend in the config panel.", "details": {}}}, status=502)
        audit(
            request,
            category=StaffActionCategory.CONFIG,
            action="sms.test",
            target_model="sms",
            target_id="",
            after={"to": phone, "backend": backend, "result_backend": result.get("backend")},
            reason=reason,
        )
        return Response({"sent": True, "backend": backend, "to": phone, "delivered": result.get("delivered")})


def _provider_payload(cfg: ProviderConfig) -> dict:
    """Panel-safe view of ProviderConfig: secrets become booleans only."""
    return {
        "smtp_host": cfg.smtp_host,
        "smtp_port": cfg.smtp_port,
        "smtp_username": cfg.smtp_username,
        "smtp_password_configured": bool(cfg.smtp_password),
        "smtp_use_tls": cfg.smtp_use_tls,
        "smtp_use_ssl": cfg.smtp_use_ssl,
        "email_from_address": cfg.email_from_address,
        "sms_provider": cfg.sms_provider,
        "sms_account_id": cfg.sms_account_id,
        "sms_secret_configured": bool(cfg.sms_auth_secret),
        "sms_from_number": cfg.sms_from_number,
        "fystack_base_url": cfg.fystack_base_url,
        "fystack_api_key_configured": bool(cfg.fystack_api_key),
        "fystack_api_secret_configured": bool(cfg.fystack_api_secret),
        "fystack_webhook_public_key": cfg.fystack_webhook_public_key,
        "fystack_treasury_wallet_id": cfg.fystack_treasury_wallet_id,
        "fystack_sweep_task_id": cfg.fystack_sweep_task_id,
        "fystack_user_wallet_type": cfg.fystack_user_wallet_type,
        "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
    }


class CpanelProvidersView(CpanelAPIView):
    """Mail/SMS provider API settings, managed from /cpanel.

    Superuser + staff MFA (PATCH is an unsafe method) + mandatory reason.
    Secret fields are write-only here: blank keeps the saved value, an
    explicit `clear_*` flag wipes it, and neither GET nor the audit trail
    ever contains a credential.
    """

    permission_classes = (IsStaff,)

    def get(self, request):
        if (denied := _superuser_required(request)) is not None:
            return denied
        return Response(_provider_payload(ProviderConfig.get_solo()))

    @transaction.atomic
    def patch(self, request):
        if (denied := _superuser_required(request)) is not None:
            return denied
        data = request.data or {}
        reason = str(data.get("reason") or "").strip()
        if not reason:
            return Response({"error": {"code": "reason_required", "message": "A reason is required.", "details": {}}}, status=400)

        cfg = ProviderConfig.get_solo()
        before = _provider_payload(cfg)

        def _bad(message):
            return Response({"error": {"code": "invalid_provider_config", "message": message, "details": {}}}, status=400)

        if "smtp_port" in data:
            try:
                port = int(data["smtp_port"])
            except (TypeError, ValueError):
                return _bad("SMTP port must be an integer.")
            if not 1 <= port <= 65535:
                return _bad("SMTP port must be between 1 and 65535.")
            cfg.smtp_port = port
        if "sms_provider" in data:
            provider = str(data["sms_provider"] or "env").strip()
            if provider not in SmsProvider.values:
                return _bad("Unknown SMS provider.")
            cfg.sms_provider = provider
        if "email_from_address" in data:
            from_address = str(data["email_from_address"] or "").strip()
            if from_address and "@" not in from_address:
                return _bad("From address must be an email address, or blank.")
            cfg.email_from_address = from_address

        if "fystack_base_url" in data:
            base_url = str(data["fystack_base_url"] or "").strip()
            if base_url and not base_url.startswith(("http://", "https://")):
                return _bad("Fystack base URL must start with http:// or https://, or be blank.")
        if "fystack_webhook_public_key" in data:
            webhook_key = str(data["fystack_webhook_public_key"] or "").strip()
            if webhook_key and not _is_hex64(webhook_key):
                return _bad("Webhook public key must be 64 hex characters (Ed25519), or blank.")
        for field in ("fystack_treasury_wallet_id", "fystack_sweep_task_id"):
            if field in data:
                raw_uuid = str(data[field] or "").strip()
                if raw_uuid and not _is_uuid(raw_uuid):
                    return _bad(f"{field} must be a UUID, or blank.")
        for field in (
            "smtp_host",
            "smtp_username",
            "sms_account_id",
            "sms_from_number",
            "fystack_base_url",
            "fystack_webhook_public_key",
            "fystack_treasury_wallet_id",
            "fystack_sweep_task_id",
            "fystack_user_wallet_type",
        ):
            if field in data:
                setattr(cfg, field, str(data[field] or "").strip())
        for field in ("smtp_use_tls", "smtp_use_ssl"):
            if field in data:
                setattr(cfg, field, bool(data[field]))

        # Secrets: blank/absent keeps the saved value; clear_* wipes it.
        if data.get("clear_smtp_password"):
            cfg.smtp_password = ""
        elif str(data.get("smtp_password") or ""):
            cfg.smtp_password = str(data["smtp_password"])
        if data.get("clear_sms_secret"):
            cfg.sms_auth_secret = ""
        elif str(data.get("sms_auth_secret") or ""):
            cfg.sms_auth_secret = str(data["sms_auth_secret"])
        if data.get("clear_fystack_api_key"):
            cfg.fystack_api_key = ""
        elif str(data.get("fystack_api_key") or ""):
            cfg.fystack_api_key = str(data["fystack_api_key"])
        if data.get("clear_fystack_api_secret"):
            cfg.fystack_api_secret = ""
        elif str(data.get("fystack_api_secret") or ""):
            cfg.fystack_api_secret = str(data["fystack_api_secret"])

        cfg.save()
        after = _provider_payload(cfg)
        audit(
            request,
            category=StaffActionCategory.CONFIG,
            action="provider.update",
            target_model="backoffice.ProviderConfig",
            target_id=cfg.pk,
            before=before,
            after=after,
            reason=reason,
        )
        return Response(after)
