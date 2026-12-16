"""User accounts, verification tiers and authentication audit.

The tier system is what makes "skip the deposit and explore first" safe: a
visitor gets a real account at tier 0 with zero privileges over money, and the
deposit wall is data (`TierLimit` rows) rather than a hardcoded rule, so
compliance can tighten limits without a deploy.

Login and security events are retained as AML evidence. Under AMLR the operator
must be able to demonstrate ongoing customer monitoring, not just point at a
one-off onboarding check.
"""
import secrets

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from apps.common.fields import EncryptedCharField, FiatAmountField
from apps.common.models import BaseModel, TimeStampedModel, UUIDPrimaryKey
from apps.common.validators import validate_e164_phone, validate_iso_country


class UserStatus(models.TextChoices):
    PENDING = "pending", "Pending email verification"
    ACTIVE = "active", "Active"
    SUSPENDED = "suspended", "Suspended"
    FROZEN = "frozen", "Frozen - funds locked"
    CLOSED = "closed", "Closed by user"
    BANNED = "banned", "Terminated for cause"


class KycTier(models.IntegerChoices):
    """Verification tiers. Tier 0 is the explore-only tier."""

    TIER_0 = 0, "Explore - no identity data, no money movement"
    TIER_1 = 1, "Basic - email and phone verified, small deposits"
    TIER_2 = 2, "Verified - identity document and liveness, withdrawals open"
    TIER_3 = 3, "Enhanced - source of funds, higher limits"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email: str, password: str | None, **extra_fields):
        if not email:
            raise ValueError("An email address is required.")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email: str, password: str | None = None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email: str, password: str | None = None, **extra_fields):
        extra_fields["is_staff"] = True
        extra_fields["is_superuser"] = True
        extra_fields.setdefault("status", UserStatus.ACTIVE)
        extra_fields.setdefault("email_verified_at", timezone.now())
        if extra_fields.get("is_staff") is not True or extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_staff and is_superuser set to True.")
        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin, UUIDPrimaryKey, TimeStampedModel):
    email = models.EmailField(max_length=254, unique=True)
    phone = models.CharField(
        max_length=20, blank=True, default="", validators=[validate_e164_phone],
        help_text="E.164 format, e.g. +353851234567.",
    )

    first_name = models.CharField(max_length=64, blank=True, default="")
    last_name = models.CharField(max_length=64, blank=True, default="")
    display_name = models.CharField(max_length=64, blank=True, default="")

    status = models.CharField(max_length=16, choices=UserStatus.choices, default=UserStatus.PENDING)
    is_active = models.BooleanField(
        default=True,
        help_text="False blocks login entirely. Use `status` for graduated restrictions.",
    )
    is_staff = models.BooleanField(default=False)

    kyc_tier = models.PositiveSmallIntegerField(
        choices=KycTier.choices, default=KycTier.TIER_0, db_index=True
    )
    kyc_approved_at = models.DateTimeField(null=True, blank=True)
    kyc_expires_at = models.DateTimeField(
        null=True, blank=True,
        help_text="CDD must be refreshed periodically; expiry downgrades the tier.",
    )

    # Residence drives which regime applies. Nationality alone is not enough
    # under MiCA, and a customer resident in a restricted jurisdiction cannot
    # be onboarded regardless of passport.
    country_of_residence = models.CharField(
        max_length=2, blank=True, default="", validators=[validate_iso_country], db_index=True
    )
    country_of_nationality = models.CharField(
        max_length=2, blank=True, default="", validators=[validate_iso_country]
    )
    is_restricted_jurisdiction = models.BooleanField(default=False)

    email_verified_at = models.DateTimeField(null=True, blank=True)
    phone_verified_at = models.DateTimeField(null=True, blank=True)

    mfa_enabled = models.BooleanField(default=False)
    mfa_required = models.BooleanField(
        default=False, help_text="Enforced for withdrawals and address-book changes."
    )
    withdrawal_lock_until = models.DateTimeField(
        null=True, blank=True,
        help_text="Temporary hold after a password or 2FA change.",
    )

    tos_version_accepted = models.CharField(max_length=32, blank=True, default="")
    privacy_version_accepted = models.CharField(max_length=32, blank=True, default="")
    accepted_at = models.DateTimeField(null=True, blank=True)
    marketing_consent = models.BooleanField(
        default=False, help_text="GDPR: consent, not legitimate interest. Opt-in only."
    )

    # Explore mode. Tier-0 accounts get a sandbox balance so the dashboard is
    # fully explorable with no deposit and no KYC. Flagged clearly everywhere it
    # is rendered so it can never be mistaken for real funds.
    is_exploring = models.BooleanField(
        default=True,
        help_text="True until the first real deposit. Enables the demo sandbox.",
    )
    onboarded_at = models.DateTimeField(null=True, blank=True)
    onboarding_step = models.CharField(max_length=32, blank=True, default="registered")

    referral_code = models.CharField(max_length=16, unique=True, blank=True, null=True)
    referred_by = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="referrals"
    )
    acquisition_source = models.CharField(max_length=64, blank=True, default="")

    risk_score = models.PositiveSmallIntegerField(
        default=0, validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Aggregate fraud/AML risk. Drives review routing, not automatic refusal.",
    )
    internal_notes = models.TextField(blank=True, default="", help_text="Staff only. Never exposed via the API.")
    suspended_reason = models.CharField(max_length=255, blank=True, default="")

    last_login_ip = models.GenericIPAddressField(null=True, blank=True)
    login_count = models.PositiveIntegerField(default=0)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("email"), name="uniq_user_email_lower"),
        ]
        indexes = [
            models.Index(fields=["status", "kyc_tier"], name="user_status_tier_idx"),
        ]
        ordering = ("-created_at",)
        verbose_name = "User"
        verbose_name_plural = "Users"

    def __str__(self) -> str:
        return self.email

    def save(self, *args, **kwargs):
        # Normalise on every write, not just via the manager: the Django admin
        # and fixtures construct User() directly and would otherwise bypass it.
        if self.email:
            self.email = self.email.strip().lower()
        if not self.referral_code:
            self.referral_code = _generate_referral_code()
        super().save(*args, **kwargs)

    @property
    def can_transact(self) -> bool:
        return self.is_active and self.status in (UserStatus.ACTIVE,)

    @property
    def can_withdraw(self) -> bool:
        if not self.can_transact:
            return False
        if self.withdrawal_lock_until and self.withdrawal_lock_until > timezone.now():
            return False
        return self.kyc_tier >= KycTier.TIER_2

    @property
    def can_rent(self) -> bool:
        return self.can_transact and self.kyc_tier >= KycTier.TIER_1

    def get_full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip() or self.email

    def get_short_name(self) -> str:
        return self.first_name or self.email.split("@")[0]


def _generate_referral_code() -> str:
    """Short, unambiguous, human-readable referral code."""
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no I, L, O, 0, 1
    return "".join(secrets.choice(alphabet) for _ in range(8))


class TierLimit(BaseModel):
    """Configurable privilege ceiling per verification tier.

    Seeded by a data migration. Compliance can change a limit in the admin and
    it takes effect immediately, which matters when a jurisdiction tightens a
    threshold and redeploying is not an option.
    """

    tier = models.PositiveSmallIntegerField(choices=KycTier.choices, unique=True)
    label = models.CharField(max_length=64)
    description = models.TextField(blank=True, default="")

    deposit_cap_eur = FiatAmountField(
        null=True, blank=True, help_text="Lifetime deposit ceiling. NULL means unlimited."
    )
    daily_withdraw_limit_eur = FiatAmountField(
        null=True, blank=True, help_text="NULL means unlimited."
    )
    monthly_withdraw_limit_eur = FiatAmountField(null=True, blank=True)
    single_withdraw_limit_eur = FiatAmountField(null=True, blank=True)

    rent_enabled = models.BooleanField(default=False)
    withdraw_enabled = models.BooleanField(default=False)
    upgrade_enabled = models.BooleanField(default=False)

    requires_email_verification = models.BooleanField(default=True)
    requires_phone_verification = models.BooleanField(default=False)
    requires_identity_document = models.BooleanField(default=False)
    requires_liveness_check = models.BooleanField(default=False)
    requires_proof_of_address = models.BooleanField(default=False)
    requires_source_of_funds = models.BooleanField(default=False)
    requires_enhanced_due_diligence = models.BooleanField(default=False)

    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("tier",)
        verbose_name = "Tier limit"

    def __str__(self) -> str:
        return f"Tier {self.tier} - {self.label}"


class VerificationPurpose(models.TextChoices):
    EMAIL = "email", "Email verification"
    PHONE = "phone", "Phone verification"
    PASSWORD_RESET = "password_reset", "Password reset"
    WITHDRAWAL_CONFIRM = "withdrawal_confirm", "Withdrawal confirmation"
    MFA_RECOVERY = "mfa_recovery", "2FA recovery"
    ACCOUNT_CLOSURE = "account_closure", "Account closure"


class VerificationToken(BaseModel):
    """Single-use, hashed, expiring tokens for all out-of-band verifications.

    Only the hash is stored. A database leak must not let an attacker confirm
    someone else's email or reset their password.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="verification_tokens")
    purpose = models.CharField(max_length=24, choices=VerificationPurpose.choices)
    token_hash = models.CharField(max_length=128, db_index=True)
    channel = models.CharField(max_length=8, default="email", help_text="email or sms")
    destination = models.CharField(max_length=254, help_text="Address the token was sent to.")
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=5)
    request_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "purpose", "token_hash"], name="uniq_verification_token"
            ),
        ]
        indexes = [models.Index(fields=["user", "purpose", "-created_at"], name="vtoken_lookup_idx")]
        ordering = ("-created_at",)

    @property
    def is_valid(self) -> bool:
        return (
            self.consumed_at is None
            and self.expires_at > timezone.now()
            and self.attempts < self.max_attempts
        )


class TotpDevice(BaseModel):
    """TOTP second factor.

    The shared secret is stored encrypted. Backup codes are stored as salted
    hashes, one per row, so a used code cannot be replayed and the plaintext set
    is never persisted.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="totp_devices")
    name = models.CharField(max_length=64, default="default")
    secret_encrypted = EncryptedCharField(help_text="TOTP shared secret, encrypted at rest.")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    use_count = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "name"], name="uniq_totp_device_name",
                condition=models.Q(confirmed_at__isnull=False),
            ),
        ]
        ordering = ("-created_at",)

    @property
    def is_confirmed(self) -> bool:
        return self.confirmed_at is not None


class BackupCode(BaseModel):
    device = models.ForeignKey(TotpDevice, on_delete=models.CASCADE, related_name="backup_codes")
    code_hash = models.CharField(max_length=128)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "code_hash"], name="uniq_backup_code")]


class LoginEventType(models.TextChoices):
    LOGIN_SUCCESS = "login_success", "Successful login"
    LOGIN_FAILED = "login_failed", "Failed login"
    LOGOUT = "logout", "Logout"
    MFA_SUCCESS = "mfa_success", "2FA passed"
    MFA_FAILED = "mfa_failed", "2FA failed"
    PASSWORD_CHANGED = "password_changed", "Password changed"
    PASSWORD_RESET_REQUESTED = "password_reset_requested", "Password reset requested"
    ACCOUNT_LOCKED = "account_locked", "Account locked"
    SESSION_REVOKED = "session_revoked", "Session revoked"


class LoginEvent(UUIDPrimaryKey, TimeStampedModel):
    """Authentication audit trail.

    `user` is nullable because a failed login against a non-existent email still
    has evidential value for credential-stuffing detection.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="login_events"
    )
    email_attempted = models.EmailField(blank=True, default="")
    event_type = models.CharField(max_length=32, choices=LoginEventType.choices, db_index=True)
    success = models.BooleanField(default=True)
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    ip_country = models.CharField(max_length=2, blank=True, default="")
    user_agent = models.CharField(max_length=512, blank=True, default="")
    mfa_used = models.BooleanField(default=False)
    request_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        indexes = [
            models.Index(fields=["user", "-created_at"], name="loginevent_user_idx"),
            models.Index(fields=["ip_address", "-created_at"], name="loginevent_ip_idx"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.event_type} {self.email_attempted or self.user_id} @ {self.created_at:%Y-%m-%d %H:%M}"


class SecurityEventType(models.TextChoices):
    SUSPICIOUS_LOGIN = "suspicious_login", "Login from unusual location"
    CREDENTIAL_STUFFING = "credential_stuffing", "Credential stuffing pattern"
    ADDRESS_BOOK_CHANGE = "address_book_change", "Withdrawal address changed"
    LARGE_WITHDRAWAL = "large_withdrawal", "Withdrawal above risk threshold"
    TIER_DOWNGRADE_REQUEST = "tier_downgrade_request", "Attempt to lower verification"
    IMPOSSIBLE_TRAVEL = "impossible_travel", "Logins from distant locations"
    DEVICE_CHANGE = "device_change", "2FA device added or removed"
    MANUAL_FLAG = "manual_flag", "Flagged by staff"


class SecurityEvent(BaseModel):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="security_events"
    )
    event_type = models.CharField(max_length=32, choices=SecurityEventType.choices, db_index=True)
    severity = models.CharField(
        max_length=8,
        choices=(("low", "Low"), ("medium", "Medium"), ("high", "High"), ("critical", "Critical")),
        default="medium",
    )
    description = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    resolved = models.BooleanField(default=False, db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="resolved_events"
    )

    class Meta:
        indexes = [models.Index(fields=["resolved", "severity", "-created_at"], name="secevent_open_idx")]
        ordering = ("-created_at",)


class ErasureRequestStatus(models.TextChoices):
    OPEN = "open", "Open"
    IN_PROGRESS = "in_progress", "In progress"
    PARTIALLY_GRANTED = "partially_granted", "Partially granted"
    REFUSED = "refused", "Refused"
    COMPLETED = "completed", "Completed"


class ErasureRequest(BaseModel):
    """GDPR Article 17 right-to-erasure request.

    Refusal is a legitimate outcome here and must be recorded with reasons:
    AMLR imposes a 5-year retention duty on CDD records, and Art. 17(3)(b)
    exempts processing required to comply with a legal obligation. The platform
    cannot honour erasure of identity documents while that duty subsists, and
    pretending otherwise would put the operator in breach of both regimes.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="erasure_requests")
    status = models.CharField(max_length=20, choices=ErasureRequestStatus.choices, default=ErasureRequestStatus.OPEN)
    requested_at = models.DateTimeField(default=timezone.now)
    requested_via = models.CharField(max_length=32, default="web")
    identity_verified = models.BooleanField(default=False)
    scope = models.JSONField(
        default=list, blank=True,
        help_text="Data categories requested, e.g. ['profile', 'kyc_documents', 'marketing'].",
    )
    granted_categories = models.JSONField(default=list, blank=True)
    refused_categories = models.JSONField(default=list, blank=True)
    legal_hold_reasons = models.JSONField(
        default=list, blank=True,
        help_text="Statutory bases preventing erasure, with retention end dates.",
    )
    response_due_at = models.DateTimeField(
        help_text="One calendar month from receipt under Art. 12(3)."
    )
    responded_at = models.DateTimeField(null=True, blank=True)
    responded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="erasure_responses"
    )
    notes = models.TextField(blank=True, default="")

    class Meta:
        indexes = [models.Index(fields=["status", "response_due_at"], name="erasure_due_idx")]
        ordering = ("-requested_at",)


class UserPreference(BaseModel):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="preference")
    locale = models.CharField(max_length=8, default="en-GB")
    timezone = models.CharField(max_length=64, default="UTC")
    theme = models.CharField(max_length=8, default="dark", choices=(("light", "Light"), ("dark", "Dark")))
    display_currency = models.CharField(max_length=3, default="EUR")
    email_notifications = models.JSONField(default=dict, blank=True)
    onboarding_dismissed = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ("id",)
