from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Sum
from rest_framework import serializers

from apps.accounts.models import UserStatus
from apps.fleet.models import MiningRig
from apps.miners.models import (
    BillingPeriod,
    MinerRigAllocationStatus,
    MinerSku,
    RewardMode,
    VirtualMiner,
    VirtualMinerStatus,
)
from apps.pricing.models import Asset


class StaffUserSerializer(serializers.Serializer):
    id = serializers.CharField()
    email = serializers.EmailField()
    status = serializers.CharField()
    kyc_tier = serializers.IntegerField()
    is_staff = serializers.BooleanField()
    is_superuser = serializers.BooleanField()
    mfa_enabled = serializers.BooleanField()
    can_withdraw = serializers.BooleanField()
    can_rent = serializers.BooleanField()
    country_of_residence = serializers.CharField()
    created_at = serializers.DateTimeField()
    last_login = serializers.DateTimeField(allow_null=True)


class StaffMinerSerializer(serializers.Serializer):
    id = serializers.CharField()
    user_email = serializers.CharField()
    sku_name = serializers.CharField()
    name = serializers.CharField()
    status = serializers.CharField()
    effective_hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    uptime_pct = serializers.DecimalField(max_digits=6, decimal_places=3)
    expires_at = serializers.DateTimeField(allow_null=True)
    is_sandbox = serializers.BooleanField()


class StaffWithdrawalSerializer(serializers.Serializer):
    id = serializers.CharField()
    user_email = serializers.CharField()
    asset = serializers.CharField()
    amount = serializers.DecimalField(max_digits=38, decimal_places=18)
    status = serializers.CharField()
    destination_address = serializers.CharField()
    eur_value = serializers.DecimalField(max_digits=38, decimal_places=8)
    requires_manual_approval = serializers.BooleanField()
    requested_at = serializers.DateTimeField()


class StaffKycSerializer(serializers.Serializer):
    id = serializers.CharField()
    user_email = serializers.CharField()
    tier = serializers.IntegerField()
    status = serializers.CharField()
    risk_level = serializers.CharField()
    risk_score = serializers.IntegerField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    is_overdue = serializers.BooleanField()


class SettingUpdateSerializer(serializers.Serializer):
    value = serializers.CharField(required=True, allow_blank=True)
    reason = serializers.CharField(required=True, max_length=255, allow_blank=False)


class SettingApprovalSerializer(serializers.Serializer):
    reason = serializers.CharField(required=True, max_length=255, allow_blank=False)


class EmailTestSerializer(serializers.Serializer):
    to = serializers.EmailField()
    reason = serializers.CharField(required=True, max_length=255, allow_blank=False)


class SmsTestSerializer(serializers.Serializer):
    phone = serializers.CharField(required=True, max_length=32)
    reason = serializers.CharField(required=True, max_length=255, allow_blank=False)


class UserStatusUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=UserStatus.choices)
    reason = serializers.CharField(max_length=255)


class MinerStatusUpdateSerializer(serializers.Serializer):
    status = serializers.CharField()
    reason = serializers.CharField(max_length=255)


class CpanelMinerSkuSerializer(serializers.ModelSerializer):
    """Read representation of a catalogue SKU, including inactive rows."""

    reward_asset = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    rental_asset = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    capacity_remaining = serializers.IntegerField(read_only=True)
    hardware_class_label = serializers.CharField(source="get_hardware_class_display", read_only=True)

    class Meta:
        model = MinerSku
        fields = (
            "id",
            "name",
            "slug",
            "tier_name",
            "description",
            "marketing_summary",
            "image_url",
            "hardware_class",
            "hardware_class_label",
            "reference_hardware",
            "algorithm",
            "reward_asset",
            "rental_asset",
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
            "capacity_remaining",
            "requires_kyc_tier",
            "restricted_countries",
            "is_featured",
            "is_active",
            "available_from",
            "available_until",
            "specs",
            "sort_order",
            "created_at",
            "updated_at",
        )


class CpanelMinerSkuWriteSerializer(serializers.ModelSerializer):
    """Create/update a catalogue SKU. Every mutation carries an audit reason."""

    reward_asset = serializers.SlugRelatedField(slug_field="slug", queryset=Asset.objects.all())
    rental_asset = serializers.SlugRelatedField(slug_field="slug", queryset=Asset.objects.all())
    specs = serializers.JSONField(required=False)
    restricted_countries = serializers.ListField(
        child=serializers.CharField(max_length=2), required=False
    )
    reason = serializers.CharField(max_length=255, allow_blank=False, write_only=True)

    class Meta:
        model = MinerSku
        fields = (
            "name",
            "slug",
            "tier_name",
            "description",
            "marketing_summary",
            "image_url",
            "hardware_class",
            "reference_hardware",
            "algorithm",
            "reward_asset",
            "rental_asset",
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
            "requires_kyc_tier",
            "restricted_countries",
            "is_featured",
            "is_active",
            "available_from",
            "available_until",
            "specs",
            "sort_order",
            "reason",
        )

    def validate_specs(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Specs must be a JSON object.")
        return value

    def validate_restricted_countries(self, value):
        countries = []
        for country in value:
            code = str(country).strip().upper()
            if len(code) != 2 or not code.isalpha():
                raise serializers.ValidationError("Use ISO alpha-2 country codes.")
            countries.append(code)
        return countries

    def _value(self, attrs, field):
        if field in attrs:
            return attrs[field]
        if self.instance is not None:
            return getattr(self.instance, field)
        return None

    def validate(self, attrs):
        # PATCH is partial, so the write-only reason is not enforced by DRF's
        # required check. It is mandatory on every mutation regardless.
        if self.partial and not attrs.get("reason"):
            raise serializers.ValidationError({"reason": "A reason is required."})

        hashrate = self._value(attrs, "base_hashrate_ths")
        power = self._value(attrs, "base_power_w")
        efficiency = self._value(attrs, "base_efficiency_jth")
        rental_price = self._value(attrs, "rental_price")

        if hashrate is not None and Decimal(hashrate) <= 0:
            raise serializers.ValidationError({"base_hashrate_ths": "Hashrate must be greater than zero."})
        if power is not None and Decimal(power) < 0:
            raise serializers.ValidationError({"base_power_w": "Power cannot be negative."})
        if rental_price is not None and Decimal(rental_price) <= 0:
            raise serializers.ValidationError({"rental_price": "Rental price must be greater than zero."})

        # Efficiency is derived only when it was omitted or explicitly zeroed,
        # and only from figures the operator actually supplied. Hashrate, power
        # and price are never invented.
        if efficiency in (None, 0, Decimal("0")) and hashrate is not None and power is not None:
            if Decimal(hashrate) > 0:
                attrs["base_efficiency_jth"] = (Decimal(power) / Decimal(hashrate)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )

        min_term = self._value(attrs, "min_term_periods")
        max_term = self._value(attrs, "max_term_periods")
        if min_term is not None and max_term is not None and min_term > max_term:
            raise serializers.ValidationError({"max_term_periods": "Maximum term must be at least the minimum term."})

        reward_mode = self._value(attrs, "reward_mode")
        fixed_daily_reward = self._value(attrs, "fixed_daily_reward")
        if reward_mode == RewardMode.FIXED_RATE and (
            fixed_daily_reward is None or Decimal(fixed_daily_reward) <= 0
        ):
            raise serializers.ValidationError(
                {"fixed_daily_reward": "A fixed-rate SKU requires a positive daily reward."}
            )

        for field in ("platform_fee_bps", "electricity_fee_bps"):
            fee = self._value(attrs, field)
            if fee is not None and int(fee) > 10_000:
                raise serializers.ValidationError({field: "Fee cannot exceed 10000 bps (100%)."})

        available_from = self._value(attrs, "available_from")
        available_until = self._value(attrs, "available_until")
        if available_from and available_until and available_until <= available_from:
            raise serializers.ValidationError(
                {"available_until": "Availability must end after it starts."}
            )
        return attrs


class CpanelMinerSerializer(serializers.ModelSerializer):
    """Staff view of a customer's provisioned miner contract."""

    user_email = serializers.CharField(source="user.email", read_only=True)
    sku_id = serializers.UUIDField(source="sku.id", read_only=True)
    sku_name = serializers.CharField(source="sku.name", read_only=True)
    sku_slug = serializers.CharField(source="sku.slug", read_only=True)
    hardware_class = serializers.CharField(source="sku.hardware_class", read_only=True)
    reference_hardware = serializers.CharField(source="sku.reference_hardware", read_only=True)
    reward_asset = serializers.SlugRelatedField(slug_field="slug", read_only=True)

    class Meta:
        model = VirtualMiner
        fields = (
            "id",
            "user_email",
            "sku_id",
            "sku_name",
            "sku_slug",
            "name",
            "hardware_class",
            "reference_hardware",
            "status",
            "algorithm",
            "reward_asset",
            "base_hashrate_ths",
            "bonus_hashrate_ths",
            "effective_hashrate_ths",
            "base_power_w",
            "bonus_power_w",
            "effective_power_w",
            "effective_efficiency_jth",
            "term_periods",
            "billing_period",
            "auto_renew",
            "provisioned_at",
            "started_at",
            "expires_at",
            "uptime_pct",
            "is_sandbox",
            "notes",
            "allocation_note",
            "created_at",
        )


class MinerProvisionSerializer(serializers.Serializer):
    """Provision a new customer miner from a catalogue SKU."""

    user_email = serializers.EmailField()
    sku = serializers.SlugRelatedField(slug_field="slug", queryset=MinerSku.objects.all())
    name = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    status = serializers.ChoiceField(
        choices=VirtualMinerStatus.choices, required=False, default=VirtualMinerStatus.PROVISIONING
    )
    term_periods = serializers.IntegerField(min_value=1, max_value=32767, required=False, default=1)
    billing_period = serializers.ChoiceField(
        choices=BillingPeriod.choices, required=False, allow_blank=True
    )
    auto_renew = serializers.BooleanField(required=False)
    started_at = serializers.DateTimeField(required=False, allow_null=True)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    allocation_note = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    is_sandbox = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(max_length=255, allow_blank=False)

    def validate(self, attrs):
        if attrs.get("status") == VirtualMinerStatus.ACTIVE and attrs.get("expires_at") is None:
            raise serializers.ValidationError(
                {"expires_at": "An active miner requires an expiry date."}
            )
        return attrs


class MinerAdminUpdateSerializer(serializers.Serializer):
    """Partial update for a provisioned miner.

    SKU and effective hashrate are deliberately absent: an existing contract
    cannot be rewritten by editing its row. Changing SKU requires terminating
    and re-provisioning (which changes the audit and customer history).
    """

    status = serializers.ChoiceField(choices=VirtualMinerStatus.choices, required=False)
    name = serializers.CharField(max_length=128, required=False, allow_blank=True)
    term_periods = serializers.IntegerField(min_value=1, max_value=32767, required=False)
    billing_period = serializers.ChoiceField(choices=BillingPeriod.choices, required=False)
    auto_renew = serializers.BooleanField(required=False)
    started_at = serializers.DateTimeField(required=False, allow_null=True)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)
    uptime_pct = serializers.DecimalField(
        max_digits=6, decimal_places=3, min_value=0, max_value=100, required=False
    )
    notes = serializers.CharField(required=False, allow_blank=True)
    allocation_note = serializers.CharField(max_length=255, required=False, allow_blank=True)
    reason = serializers.CharField(max_length=255, allow_blank=False)

    FORBIDDEN_FIELDS = frozenset(
        {
            "sku",
            "sku_id",
            "user",
            "user_email",
            "algorithm",
            "reward_asset",
            "base_hashrate_ths",
            "bonus_hashrate_ths",
            "effective_hashrate_ths",
            "base_power_w",
            "bonus_power_w",
            "effective_power_w",
            "effective_efficiency_jth",
            "is_sandbox",
        }
    )

    def validate(self, attrs):
        forbidden = sorted(self.FORBIDDEN_FIELDS.intersection(self.initial_data))
        if forbidden:
            raise serializers.ValidationError(
                dict.fromkeys(
                    forbidden,
                    "This field is provisioned from the SKU and cannot be changed. "
                    "Terminate and re-provision to change it.",
                )
            )
        if not (set(attrs) - {"reason"}):
            raise serializers.ValidationError({"non_field_errors": "At least one editable field is required."})

        miner = self.context.get("miner")
        if miner is not None:
            status = attrs.get("status", miner.status)
            expires_at = attrs.get("expires_at", miner.expires_at)
            if status == VirtualMinerStatus.ACTIVE and expires_at is None:
                raise serializers.ValidationError(
                    {"expires_at": "An active miner requires an expiry date."}
                )
        return attrs


class KycDecisionSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    code = serializers.CharField(max_length=32, required=False, allow_blank=True, default="reviewer_decision")
    risk_level = serializers.CharField(max_length=12, required=False, default="low")


class KycDocumentDecisionSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class WithdrawalDecisionSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, allow_blank=False)


class AnnouncementSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=190)
    body = serializers.CharField()
    severity = serializers.CharField()
    audience = serializers.CharField()
    publish_from = serializers.DateTimeField(required=False)
    publish_until = serializers.DateTimeField(required=False, allow_null=True)
    is_published = serializers.BooleanField(default=False)
    pinned = serializers.BooleanField(default=False)
    requires_acknowledgement = serializers.BooleanField(default=False)


class StaffRoleSerializer(serializers.Serializer):
    is_staff = serializers.BooleanField(required=False)
    is_superuser = serializers.BooleanField(required=False)
    group = serializers.CharField(max_length=64, required=False, allow_blank=True)
    remove_group = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(max_length=255)


class CpanelRigSerializer(serializers.ModelSerializer):
    """Staff read representation of a physical rig, including its simulated
    operating state and latest telemetry."""

    facility_code = serializers.CharField(source="facility.code", read_only=True)
    facility_name = serializers.CharField(source="facility.name", read_only=True)
    facility_country = serializers.CharField(source="facility.country", read_only=True)
    allocated_miner_count = serializers.SerializerMethodField(read_only=True)
    active_allocated_hashrate_ths = serializers.SerializerMethodField(read_only=True)
    reserved_hashrate_ths = serializers.SerializerMethodField(read_only=True)
    telemetry_secret_configured = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = MiningRig
        fields = (
            "id",
            "name",
            "serial_number",
            "facility_code",
            "facility_name",
            "facility_country",
            "make",
            "model",
            "algorithm",
            "nominal_hashrate_ths",
            "measured_hashrate_ths",
            "power_draw_w",
            "efficiency_jth",
            "status",
            "operating_mode",
            "fan_mode",
            "manual_fan_pct",
            "temp_limit_c",
            "fault_state",
            "fault_board",
            "fault_details",
            "fault_injected_at",
            "is_sellable",
            "sellable_hashrate_ths",
            "sim_state",
            "allocated_miner_count",
            "active_allocated_hashrate_ths",
            "reserved_hashrate_ths",
            "collector_url",
            "telemetry_secret_configured",
            "last_collector_at",
            "last_collector_status",
            "last_collector_error",
            "management_ip",
            "firmware_version",
            "deployed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_allocated_miner_count(self, obj: MiningRig) -> int:
        return obj.allocated_miners.count()

    def _allocation_total(self, obj: MiningRig, status_value: str) -> str:
        total = obj.capacity_allocations.filter(status=status_value).aggregate(
            total=Sum("reserved_hashrate_ths")
        )["total"] or Decimal("0")
        return str(total)

    def get_active_allocated_hashrate_ths(self, obj: MiningRig) -> str:
        return self._allocation_total(obj, MinerRigAllocationStatus.ACTIVE)

    def get_reserved_hashrate_ths(self, obj: MiningRig) -> str:
        return self._allocation_total(obj, MinerRigAllocationStatus.RESERVED)

    def get_telemetry_secret_configured(self, obj: MiningRig) -> bool:
        return bool(obj.telemetry_secret)


class CpanelRigControlSerializer(serializers.Serializer):
    """Staff write serializer for rig operating controls. Every mutation
    requires an audit reason."""

    operating_mode = serializers.ChoiceField(
        choices=(
            ("eco", "Eco - reduced hashrate and power"),
            ("normal", "Normal - nameplate operation"),
            ("turbo", "Turbo - increased hashrate at higher heat"),
        ),
        required=False,
    )
    fan_mode = serializers.ChoiceField(
        choices=(
            ("auto", "Automatic fan curve"),
            ("manual", "Manual fixed fan speed"),
            ("max", "Maximum cooling"),
        ),
        required=False,
    )
    manual_fan_pct = serializers.IntegerField(min_value=20, max_value=100, required=False)
    temp_limit_c = serializers.IntegerField(min_value=75, max_value=105, required=False)
    reason = serializers.CharField(max_length=255, allow_blank=False)


class CpanelRigFaultSerializer(serializers.Serializer):
    """Staff write serializer for fault injection and acknowledgement."""

    fault_state = serializers.ChoiceField(
        choices=(
            ("none", "Clear fault"),
            ("thermal", "Thermal fault"),
            ("performance", "Performance fault"),
            ("board", "Hashboard fault"),
        ),
        required=False,
    )
    fault_board = serializers.IntegerField(min_value=0, max_value=2, required=False, allow_null=True)
    fault_details = serializers.CharField(max_length=255, required=False, allow_blank=True)
    reason = serializers.CharField(max_length=255, allow_blank=False)

class CpanelLegacyAllocationCurrentRigSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    serial_number = serializers.CharField()
    facility_code = serializers.CharField()
    status = serializers.CharField()
    allocated_hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    conservative_legacy_claim = serializers.BooleanField()


class CpanelLegacyAllocationMinerSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    user_email = serializers.EmailField()
    miner_name = serializers.CharField(allow_blank=True)
    sku_name = serializers.CharField()
    algorithm = serializers.CharField()
    status = serializers.CharField()
    effective_hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    expires_at = serializers.DateTimeField(allow_null=True)
    created_at = serializers.DateTimeField()
    current_rigs = CpanelLegacyAllocationCurrentRigSerializer(many=True)


class CpanelPhysicalRigCandidateSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    serial_number = serializers.CharField()
    facility_code = serializers.CharField()
    facility_name = serializers.CharField()
    country = serializers.CharField()
    algorithm = serializers.CharField()
    status = serializers.CharField()
    fresh_real_hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    committed_hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    available_hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    telemetry_source = serializers.CharField()

class CpanelLegacyAllocationResponseSerializer(serializers.Serializer):
    unbacked_miners = CpanelLegacyAllocationMinerSerializer(many=True)
    eligible_rigs = CpanelPhysicalRigCandidateSerializer(many=True)
    selected_miner_id = serializers.UUIDField(allow_null=True)
    manual_review_required = serializers.IntegerField()

class CpanelLegacyAllocationItemSerializer(serializers.Serializer):
    rig_id = serializers.UUIDField()
    hashrate_ths = serializers.DecimalField(
        max_digits=38,
        decimal_places=18,
        min_value=Decimal("0.000000000000000001"),
    )

class CpanelLegacyAllocationReconcileSerializer(serializers.Serializer):
    allocations = CpanelLegacyAllocationItemSerializer(many=True, allow_empty=False)
    reason = serializers.CharField(max_length=255, allow_blank=False)

    def validate(self, attrs):
        rig_ids = [item["rig_id"] for item in attrs["allocations"]]
        if len(rig_ids) != len(set(rig_ids)):
            raise serializers.ValidationError({"allocations": "A physical rig can appear only once."})
        return attrs

class CpanelLegacyAllocationResultItemSerializer(serializers.Serializer):
    allocation_id = serializers.UUIDField()
    rig_id = serializers.UUIDField()
    rig_name = serializers.CharField()
    hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)

class CpanelLegacyAllocationResultSerializer(serializers.Serializer):
    miner_id = serializers.UUIDField()
    status = serializers.CharField()
    effective_hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    allocated_hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    allocations = CpanelLegacyAllocationResultItemSerializer(many=True)


class CpanelPhysicalAllocationLedgerItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    rig_id = serializers.UUIDField()
    rig_name = serializers.CharField()
    rig_serial_number = serializers.CharField()
    facility_code = serializers.CharField()
    facility_name = serializers.CharField()
    facility_country = serializers.CharField()
    miner_id = serializers.UUIDField(allow_null=True)
    miner_name = serializers.CharField(allow_blank=True)
    user_email = serializers.EmailField(allow_null=True)
    order_id = serializers.UUIDField(allow_null=True)
    unit_index = serializers.IntegerField()
    hashrate_ths = serializers.DecimalField(max_digits=38, decimal_places=18)
    status = serializers.CharField()
    reserved_until = serializers.DateTimeField()
    activated_at = serializers.DateTimeField(allow_null=True)
    released_at = serializers.DateTimeField(allow_null=True)
    release_reason = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()


class CpanelFleetOperationsRigSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    serial_number = serializers.CharField()
    status = serializers.CharField()
    algorithm = serializers.CharField()
    measured_hashrate_ths = serializers.CharField()
    telemetry_source = serializers.CharField(allow_blank=True)
    telemetry_recorded_at = serializers.DateTimeField(allow_null=True)
    real_telemetry_fresh = serializers.BooleanField()
    collector_status = serializers.CharField()
    collector_at = serializers.DateTimeField(allow_null=True)
    collector_error = serializers.CharField(allow_blank=True)
    active_maintenance = serializers.BooleanField()


class CpanelFleetOperationsFacilitySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    country = serializers.CharField()
    status = serializers.CharField()
    counts = serializers.DictField(child=serializers.IntegerField())
    active_maintenance_windows = serializers.IntegerField()
    rigs = CpanelFleetOperationsRigSerializer(many=True)


class CpanelFleetOperationsResponseSerializer(serializers.Serializer):
    generated_at = serializers.DateTimeField()
    telemetry_freshness_minutes = serializers.IntegerField()
    totals = serializers.DictField(child=serializers.IntegerField())
    facilities = CpanelFleetOperationsFacilitySerializer(many=True)


class UserBulkStatusSerializer(serializers.Serializer):
    """Bulk account action applied to a set of user ids."""

    user_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=200)
    status = serializers.ChoiceField(choices=UserStatus.choices)
    reason = serializers.CharField(max_length=255)


class LandingContentSerializer(serializers.Serializer):
    """Admin-editable landing-page copy.

    Every field is optional on write; the view merges into the stored JSON so a
    partial save never wipes untouched sections. Lists use ``child`` so empty
    lists round-trip (a plain ``ListField`` treats [] as missing).
    """

    hero_badge = serializers.CharField(required=False, allow_blank=True, max_length=120)
    hero_title = serializers.CharField(required=False, allow_blank=True, max_length=200)
    hero_title_accent = serializers.CharField(required=False, allow_blank=True, max_length=120)
    hero_subtitle = serializers.CharField(required=False, allow_blank=True, max_length=600)

    class _StepSerializer(serializers.Serializer):
        title = serializers.CharField(max_length=120)
        body = serializers.CharField(max_length=1000)

    steps = serializers.ListField(child=_StepSerializer(), required=False, max_length=8)

    class _TransparencySerializer(serializers.Serializer):
        icon = serializers.CharField(max_length=32)
        label = serializers.CharField(max_length=80)
        value = serializers.CharField(max_length=80)
        note = serializers.CharField(max_length=240)

    transparency = serializers.ListField(child=_TransparencySerializer(), required=False, max_length=8)

    class _SecuritySerializer(serializers.Serializer):
        icon = serializers.CharField(max_length=32)
        title = serializers.CharField(max_length=120)
        body = serializers.CharField(max_length=1000)

    security = serializers.ListField(child=_SecuritySerializer(), required=False, max_length=8)
