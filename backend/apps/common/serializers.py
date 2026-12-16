"""Serializers for the public platform-metadata endpoint."""
from rest_framework import serializers


class PlatformInfoSerializer(serializers.Serializer):
    name = serializers.CharField()
    version = serializers.CharField()
    jurisdiction = serializers.CharField()
    casp_regulator = serializers.CharField(allow_blank=True)
    casp_licence_ref = serializers.CharField(allow_blank=True)


class PlatformTierLimitSerializer(serializers.Serializer):
    """Public, flattened view of a verification tier.

    Deliberately named apart from `apps.accounts.serializers.TierLimitSerializer`
    (which exposes the full editable model). Two components sharing the name
    "TierLimit" makes drf-spectacular emit whichever it resolved last, so the
    generated client types would silently be wrong for one of them.
    """

    tier = serializers.IntegerField()
    label = serializers.CharField()
    deposit_cap_eur = serializers.FloatField(allow_null=True)
    single_withdraw_limit_eur = serializers.FloatField(allow_null=True)
    withdraw_enabled = serializers.BooleanField()
    rent_enabled = serializers.BooleanField()


class OnboardingInfoSerializer(serializers.Serializer):
    explore_without_deposit = serializers.BooleanField()
    tier_limits = PlatformTierLimitSerializer(many=True)


class ComplianceInfoSerializer(serializers.Serializer):
    travel_rule_threshold_eur = serializers.IntegerField()
    restricted_countries = serializers.ListField(child=serializers.CharField(), allow_empty=True)
    kyc_retention_years = serializers.IntegerField()


class MiningInfoSerializer(serializers.Serializer):
    accrual_epoch_minutes = serializers.IntegerField()
    reward_mode_default = serializers.CharField()
    yields_are_variable = serializers.BooleanField()


class CountrySerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class NoticeSerializer(serializers.Serializer):
    """One live customer notice, annotated for the requesting user."""

    id = serializers.UUIDField()
    title = serializers.CharField()
    body = serializers.CharField()
    severity = serializers.CharField()
    pinned = serializers.BooleanField()
    requires_acknowledgement = serializers.BooleanField()
    publish_from = serializers.DateTimeField()
    acknowledged = serializers.BooleanField()


class NoticeListSerializer(serializers.Serializer):
    """Response shape of GET /api/v1/notices/."""

    results = NoticeSerializer(many=True)


class NoticeAcknowledgementSerializer(serializers.Serializer):
    """Response shape of POST /api/v1/notices/<uuid:pk>/acknowledge/."""

    id = serializers.UUIDField()
    acknowledged = serializers.BooleanField()


class MarketingStepSerializer(serializers.Serializer):
    title = serializers.CharField()
    body = serializers.CharField()


class MarketingTransparencySerializer(serializers.Serializer):
    icon = serializers.CharField()
    label = serializers.CharField()
    value = serializers.CharField()
    note = serializers.CharField()


class MarketingSecuritySerializer(serializers.Serializer):
    icon = serializers.CharField()
    title = serializers.CharField()
    body = serializers.CharField()


class MarketingContentSerializer(serializers.Serializer):
    """Admin-editable landing copy surfaced publicly via /meta/."""

    hero_badge = serializers.CharField(allow_blank=True)
    hero_title = serializers.CharField(allow_blank=True)
    hero_title_accent = serializers.CharField(allow_blank=True)
    hero_subtitle = serializers.CharField(allow_blank=True)
    steps = MarketingStepSerializer(many=True)
    transparency = MarketingTransparencySerializer(many=True)
    security = MarketingSecuritySerializer(many=True)


class PlatformMetaSerializer(serializers.Serializer):
    """Response shape of GET /api/v1/meta/.

    Explicit rather than inferred so the generated OpenAPI schema documents the
    contract the React client codes against.
    """

    platform = PlatformInfoSerializer()
    onboarding = OnboardingInfoSerializer()
    compliance = ComplianceInfoSerializer()
    mining = MiningInfoSerializer()
    marketing = MarketingContentSerializer()
    countries = CountrySerializer(many=True)
