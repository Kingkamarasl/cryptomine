"""Account and onboarding serialisers.

Two conventions worth noting:

* **Nothing sensitive is ever serialised out.** `internal_notes`, password
  hashes and `EncryptedCharField` values are excluded by allowlisting fields
  rather than blacklisting them, so a new model field cannot leak by default.
* **Capabilities are computed server-side and sent to the client.** The SPA uses
  them to gate the UI, but every endpoint re-checks against the database - a
  client that ignores them gets a 403, not a free withdrawal.
"""
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from apps.common.validators import validate_e164_phone, validate_iso_country

from . import services
from .models import KycTier, TierLimit, User, UserPreference


class TokenObtainSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["email"] = user.email
        token["tier"] = user.kyc_tier
        token["status"] = user.status
        token["exploring"] = user.is_exploring
        token["mfa"] = user.mfa_enabled
        token["can_withdraw"] = user.can_withdraw
        return token


def issue_token_pair(user: User) -> dict:
    """Return access/refresh strings for a user."""
    refresh = TokenObtainSerializer.get_token(user)
    return {"refresh": str(refresh), "access": str(refresh.access_token)}


# --- Registration -----------------------------------------------------------


class RegisterSerializer(serializers.Serializer):
    """Account creation. Requires no deposit and no identity data.

    The account starts at tier 0 and `is_exploring=True`; the deposit wall is
    enforced later by `TierLimit`, not here.
    """

    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(write_only=True, min_length=10, max_length=128)
    password_confirm = serializers.CharField(write_only=True)
    first_name = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    last_name = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    country_of_residence = serializers.CharField(max_length=2, required=False, allow_blank=True, default="")
    marketing_consent = serializers.BooleanField(required=False, default=False)
    tos_version = serializers.CharField(max_length=32)
    privacy_version = serializers.CharField(max_length=32)
    referral_code = serializers.CharField(max_length=16, required=False, allow_blank=True, default="")
    acquisition_source = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")

    def validate_country_of_residence(self, value: str) -> str:
        if value:
            validate_iso_country(value.upper())
        return value.upper()

    def validate_password(self, value: str) -> str:
        # Full-model validation needs the user, which does not exist yet, so the
        # attribute-similarity check runs again in validate().
        validate_password(value)
        return value

    def validate(self, attrs: dict) -> dict:
        if attrs["password"] != attrs.pop("password_confirm"):
            raise DjangoValidationError({"password_confirm": "Passwords do not match."})
        # Re-run against a prospective user so the similarity validator can
        # compare the password with the email address being registered.
        validate_password(attrs["password"], user=User(email=attrs["email"]))
        return attrs

    def create(self, validated_data: dict) -> User:
        from apps.common.middleware import client_ip

        request = self.context.get("request")
        return services.register_user(
            email=validated_data["email"],
            password=validated_data["password"],
            country_of_residence=validated_data.get("country_of_residence", ""),
            first_name=validated_data.get("first_name", ""),
            last_name=validated_data.get("last_name", ""),
            marketing_consent=validated_data.get("marketing_consent", False),
            tos_version=validated_data["tos_version"],
            privacy_version=validated_data["privacy_version"],
            referral_code=validated_data.get("referral_code", ""),
            acquisition_source=validated_data.get("acquisition_source", ""),
            request_ip=client_ip(request) if request is not None else None,
        )


# --- Profile ----------------------------------------------------------------


class TierLimitSerializer(serializers.ModelSerializer):
    class Meta:
        model = TierLimit
        fields = (
            "tier",
            "label",
            "description",
            "deposit_cap_eur",
            "single_withdraw_limit_eur",
            "daily_withdraw_limit_eur",
            "monthly_withdraw_limit_eur",
            "rent_enabled",
            "withdraw_enabled",
            "upgrade_enabled",
            "requires_email_verification",
            "requires_phone_verification",
            "requires_identity_document",
            "requires_liveness_check",
            "requires_proof_of_address",
            "requires_source_of_funds",
            "requires_enhanced_due_diligence",
        )


class UserSerializer(serializers.ModelSerializer):
    """The authenticated user's own profile plus computed capabilities."""

    tier_label = serializers.SerializerMethodField()
    tier_limits = serializers.SerializerMethodField()
    next_tier_requirements = serializers.SerializerMethodField()
    withdrawal_locked_until = serializers.DateTimeField(source="withdrawal_lock_until", read_only=True)
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id",
            "email",
            "phone",
            "first_name",
            "last_name",
            "display_name",
            "full_name",
            "status",
            "kyc_tier",
            "tier_label",
            "tier_limits",
            "next_tier_requirements",
            "kyc_approved_at",
            "kyc_expires_at",
            "country_of_residence",
            "email_verified_at",
            "phone_verified_at",
            "mfa_enabled",
            "is_staff",
            "is_superuser",
            "withdrawal_locked_until",
            "is_exploring",
            "onboarded_at",
            "onboarding_step",
            "marketing_consent",
            "tos_version_accepted",
            "privacy_version_accepted",
            "referral_code",
            "can_transact",
            "can_withdraw",
            "can_rent",
            "created_at",
        )
        read_only_fields = fields

    def get_full_name(self, obj: User) -> str:
        return obj.get_full_name()

    def get_tier_label(self, obj: User) -> str:
        return KycTier(obj.kyc_tier).label if obj.kyc_tier in KycTier.values else "Explore"

    def get_tier_limits(self, obj: User) -> dict:
        limit = TierLimit.objects.filter(tier=obj.kyc_tier, is_active=True).first()
        return TierLimitSerializer(limit).data if limit else {}

    def get_next_tier_requirements(self, obj: User) -> dict:
        """What is still missing to reach the next tier.

        Returned as data so the onboarding UI can render the exact remaining
        steps instead of hardcoding a ladder that drifts from the table.
        """
        limit = TierLimit.objects.filter(tier=obj.kyc_tier + 1, is_active=True).first()
        if limit is None:
            return {"tier": None, "missing": []}

        missing = []
        if limit.requires_email_verification and obj.email_verified_at is None:
            missing.append("email_verification")
        if limit.requires_phone_verification and obj.phone_verified_at is None:
            missing.append("phone_verification")
        if limit.requires_identity_document:
            missing.append("identity_document")
        if limit.requires_liveness_check:
            missing.append("liveness_check")
        if limit.requires_proof_of_address:
            missing.append("proof_of_address")
        if limit.requires_source_of_funds:
            missing.append("source_of_funds")
        if limit.requires_enhanced_due_diligence:
            missing.append("enhanced_due_diligence")

        return {"tier": limit.tier, "label": limit.label, "missing": missing}


class ProfileUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ("first_name", "last_name", "display_name", "marketing_consent")

    def validate_marketing_consent(self, value: bool):
        """Signal the change rather than writing to the kyc app directly.

        `accounts` sits below `kyc` in the dependency order; the kyc app owns the
        consent record and connects a receiver, so opting out is evidenced there
        without accounts importing it.
        """
        from .signals import marketing_consent_changed

        user = self.instance
        if value is False and user.marketing_consent:
            marketing_consent_changed.send(sender=User, user=user, granted=False)
        elif value is True and not user.marketing_consent:
            marketing_consent_changed.send(sender=User, user=user, granted=True)
        return value


class PreferencesSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserPreference
        fields = ("locale", "timezone", "theme", "display_currency", "email_notifications")


# --- Verification -----------------------------------------------------------


class SendEmailVerificationSerializer(serializers.Serializer):
    """No input: the address comes from the authenticated user.

    Accepting an address here would let one account trigger mail to any other.
    """


class VerifyEmailSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=128)


class SendPhoneCodeSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)

    def validate_phone(self, value: str) -> str:
        validate_e164_phone(value)
        return value


class VerifyPhoneSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=12)


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=10, max_length=128)

    def validate_new_password(self, value: str) -> str:
        validate_password(value, user=self.context["request"].user)
        return value


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=128)
    new_password = serializers.CharField(write_only=True, min_length=10, max_length=128)

    def validate_new_password(self, value: str) -> str:
        validate_password(value)
        return value


class LogoutSerializer(serializers.Serializer):
    """Refresh token to blacklist on sign-out.

    Optional, so a client that has already lost the token can still record a
    clean logout; the access token expires on its own within 15 minutes.
    """

    refresh = serializers.CharField(required=False, allow_blank=True)


class LoginSerializer(serializers.Serializer):
    """Email + password, or the password with an MFA code for enabled accounts."""

    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)
    mfa_code = serializers.CharField(required=False, allow_blank=True, write_only=True)
    user = UserSerializer(read_only=True)
    mfa_required = serializers.BooleanField(read_only=True)


class MfaEnrolmentConfirmSerializer(serializers.Serializer):
    device_id = serializers.UUIDField()
    code = serializers.CharField(min_length=6, max_length=12)


class MfaVerifySerializer(serializers.Serializer):
    code = serializers.CharField(min_length=6, max_length=12)


# --- Onboarding state -------------------------------------------------------


class OnboardingStateSerializer(serializers.Serializer):
    """Everything the onboarding wizard needs to decide what to show next.

    One call rather than four, because the wizard renders step availability
    before the user has interacted with anything.
    """

    tier = serializers.IntegerField()
    is_exploring = serializers.BooleanField()
    onboarding_step = serializers.CharField()
    email_verified = serializers.BooleanField()
    phone_verified = serializers.BooleanField()
    kyc_case_status = serializers.CharField(allow_blank=True)
    kyc_case_tier = serializers.IntegerField(allow_null=True)
    deposit_required_to_continue = serializers.BooleanField()
    remaining_steps = serializers.ListField(child=serializers.CharField())
    tier_limits = TierLimitSerializer(many=True)
