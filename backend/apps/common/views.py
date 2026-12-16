"""Platform metadata endpoints consumed by the React client at boot.

Deliberately unauthenticated and deliberately free of anything sensitive: the
frontend needs tier limits, supported assets and jurisdiction notices before a
user has registered, and the explore-mode onboarding path depends on it.
"""
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.backoffice.models import AcknowledgedAnnouncement, PlatformAnnouncement
from apps.miners.models import VirtualMiner

from .countries import COUNTRIES
from .middleware import client_ip
from .platform_settings import get_platform_setting, travel_rule_threshold_eur
from .serializers import NoticeAcknowledgementSerializer, NoticeListSerializer, PlatformMetaSerializer


def _marketing_content():
    """Landing-page copy stored by /cpanel (PlatformSetting `landing.content`)."""
    stored = get_platform_setting("landing.content", None)
    merged = {
        "hero_badge": "",
        "hero_title": "",
        "hero_title_accent": "",
        "hero_subtitle": "",
        "steps": [],
        "transparency": [],
        "security": [],
    }
    if isinstance(stored, dict):
        for key in list(merged):
            value = stored.get(key)
            if value not in (None, ""):
                merged[key] = value
    return merged


@method_decorator(cache_page(60), name="dispatch")
class PlatformMetaView(APIView):
    """Static configuration the SPA renders from.

    `tier_limits` drives the deposit wall and the "explore without depositing"
    path: tier 0 is visible and usable, so a visitor can inspect the platform
    before committing funds.
    """

    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(responses=PlatformMetaSerializer)
    def get(self, _request):
        payload = {
            "platform": {
                "name": "CryptoMine",
                "version": "0.1.0",
                "jurisdiction": settings.COMPLIANCE["HOME_JURISDICTION"],
                "casp_regulator": settings.COMPLIANCE["CASP_REGULATOR"],
                "casp_licence_ref": settings.COMPLIANCE["CASP_LICENCE_REF"],
            },
            "onboarding": {
                "explore_without_deposit": True,
                "tier_limits": [
                    {"tier": tier, **limits} for tier, limits in settings.DEFAULT_TIER_LIMITS.items()
                ],
            },
            "compliance": {
                "travel_rule_threshold_eur": travel_rule_threshold_eur(),
                "restricted_countries": settings.COMPLIANCE["RESTRICTED_COUNTRIES"],
                "kyc_retention_years": settings.COMPLIANCE["KYC_RETENTION_YEARS"],
            },
            # Admin-editable landing copy; empty fields fall back to the
            # constants shipped in Landing.tsx. No user data -> cache-safe.
            "marketing": _marketing_content(),
            # Global ISO country list for registration/KYC selects. The
            # platform onboards worldwide except RESTRICTED_COUNTRIES above.
            "countries": COUNTRIES,
            "mining": {
                "accrual_epoch_minutes": settings.MINING["ACCRUAL_EPOCH_MINUTES"],
                "reward_mode_default": "pro_rata_actual",
                # Surfaced to users: rewards track what the fleet actually
                # mined, so they vary. Never present this as a fixed yield.
                "yields_are_variable": True,
            },
        }
        serializer = PlatformMetaSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


def _notice_miner_algorithms(user) -> set:
    return set(VirtualMiner.objects.filter(user=user).values_list("algorithm", flat=True))


def _notice_visible_to_user(announcement, user, miner_algorithms: set) -> bool:
    """Audience gate for one announcement; unknown audiences fail closed."""
    audience = announcement.audience
    kyc_tier = getattr(user, "kyc_tier", 0) or 0
    if audience == "all":
        return True
    if audience == "tier0":
        return kyc_tier == 0
    if audience == "verified":
        return kyc_tier >= 2
    if audience == "renters":
        return bool(miner_algorithms)
    if audience == "affected_by_epoch":
        if not announcement.affected_algorithm:
            return bool(miner_algorithms)
        return announcement.affected_algorithm in miner_algorithms
    return False


def _live_announcements():
    """Published announcements inside their live window (Meta ordering)."""
    now = timezone.now()
    return PlatformAnnouncement.objects.filter(is_published=True, publish_from__lte=now).filter(
        Q(publish_until__isnull=True) | Q(publish_until__gte=now)
    )


class NoticeListView(APIView):
    """Live announcements visible to the requesting customer.

    Per-user and uncacheable: never wrap in cache_page.
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(summary="My customer notices", responses={200: NoticeListSerializer})
    def get(self, request):
        miner_algorithms = _notice_miner_algorithms(request.user)
        acknowledged_ids = set(
            AcknowledgedAnnouncement.objects.filter(user=request.user).values_list("announcement_id", flat=True)
        )
        rows = []
        for announcement in _live_announcements():
            if not announcement.is_live:
                continue
            if not _notice_visible_to_user(announcement, request.user, miner_algorithms):
                continue
            rows.append({
                "id": announcement.pk,
                "title": announcement.title,
                "body": announcement.body,
                "severity": announcement.severity,
                "pinned": announcement.pinned,
                "requires_acknowledgement": announcement.requires_acknowledgement,
                "publish_from": announcement.publish_from,
                "acknowledged": announcement.pk in acknowledged_ids,
            })
        return Response(NoticeListSerializer({"results": rows}).data)


class NoticeAcknowledgeView(APIView):
    """Idempotently acknowledge one live, visible notice."""

    permission_classes = (IsAuthenticated,)

    @extend_schema(summary="Acknowledge a customer notice", request=None, responses={200: NoticeAcknowledgementSerializer})
    def post(self, request, pk):
        announcement = PlatformAnnouncement.objects.filter(pk=pk).first()
        if (
            announcement is None
            or not announcement.is_live
            or not _notice_visible_to_user(announcement, request.user, _notice_miner_algorithms(request.user))
        ):
            return Response({"error": {"code": "not_found", "message": "Notice not found.", "details": {}}}, status=404)
        AcknowledgedAnnouncement.objects.get_or_create(
            announcement=announcement,
            user=request.user,
            defaults={"ip_address": client_ip(request) or None},
        )
        return Response(NoticeAcknowledgementSerializer({"id": announcement.pk, "acknowledged": True}).data)
