"""Operational control surface for staff.

Two things live here that would otherwise be settings changes requiring a
deploy, and on a platform under MiCA that is not acceptable:

* `PlatformSetting` holds runtime-tunable operational parameters - maintenance
  mode, the capacity utilisation ceiling, fee defaults, the travel-rule
  threshold. When a regulator changes a threshold or a rig farm goes down, the
  operator needs to react in minutes. Each change is versioned with the actor
  and the reason, because "who moved this number" is the first question an
  audit asks.

* `StaffAction` records privileged operations performed outside the KYC queue:
  approving a withdrawal, posting a manual ledger adjustment, changing a tier by
  hand, overriding a shortfall. AMLR expects the operator to evidence that
  sensitive actions were taken by an identified person with a recorded reason.
  Dual-authorisation actions record both the requester and the approver.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.common.fields import EncryptedCharField, FiatAmountField
from apps.common.models import BaseModel


class SettingValueType(models.TextChoices):
    STRING = "string", "String"
    INTEGER = "integer", "Integer"
    DECIMAL = "decimal", "Decimal"
    BOOLEAN = "boolean", "Boolean"
    JSON = "json", "JSON"


class PlatformSetting(BaseModel):
    """A runtime-tunable operational parameter.

    Values are stored as strings and cast on read according to `value_type`, so
    the table stays simple and a typo cannot silently change the type of a
    control that governs money movement.
    """

    key = models.CharField(max_length=128, unique=True, help_text="Dotted key, e.g. mining.capacity_ceiling")
    value = models.TextField(blank=True, default="")
    value_type = models.CharField(max_length=10, choices=SettingValueType.choices, default=SettingValueType.STRING)
    category = models.CharField(
        max_length=32, default="general", db_index=True,
        help_text="compliance, mining, custody, commerce, feature_flags.",
    )
    description = models.TextField(blank=True, default="")
    unit = models.CharField(max_length=32, blank=True, default="", help_text="EUR, bps, pct, TH/s, minutes...")

    is_sensitive = models.BooleanField(
        default=False, help_text="Masked in the admin list and never returned by the public API."
    )
    requires_dual_authorisation = models.BooleanField(
        default=False, help_text="Change needs a second approver before it takes effect."
    )
    editable_by_groups = models.JSONField(default=list, blank=True, help_text="Group names allowed to edit.")

    pending_value = models.TextField(
        blank=True, default="",
        help_text="Proposed value awaiting the second approver, when dual authorisation is required.",
    )
    pending_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="pending_setting_changes"
    )
    pending_requested_at = models.DateTimeField(null=True, blank=True)
    pending_reason = models.CharField(max_length=255, blank=True, default="")

    version = models.PositiveIntegerField(default=1)
    last_changed_at = models.DateTimeField(null=True, blank=True)
    last_changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="setting_changes"
    )
    change_reason = models.CharField(max_length=255, blank=True, default="")

    is_active = models.BooleanField(default=True)

    class Meta:
        indexes = [models.Index(fields=["category", "is_active"], name="setting_category_idx")]
        ordering = ("category", "key")

    def __str__(self) -> str:
        shown = "••••••" if self.is_sensitive else self.value
        return f"{self.key} = {shown}"

    @property
    def has_pending_change(self) -> bool:
        return bool(self.pending_value) and self.pending_value != self.value

    def typed_value(self):
        """Cast the stored string to its declared type."""
        import json

        if self.value_type == SettingValueType.BOOLEAN:
            return self.value.strip().lower() in ("1", "true", "yes", "on")
        if self.value_type == SettingValueType.INTEGER:
            return int(self.value)
        if self.value_type == SettingValueType.DECIMAL:
            from decimal import Decimal

            return Decimal(self.value)
        if self.value_type == SettingValueType.JSON:
            return json.loads(self.value)
        return self.value

    def apply_pending(self, approver, reason: str = "") -> None:
        """Promote a dual-authorisation change. Records both parties."""
        if not self.has_pending_change:
            return
        self.value = self.pending_value
        self.pending_value = ""
        self.pending_requested_by = None
        self.pending_requested_at = None
        self.pending_reason = ""
        self.version += 1
        self.last_changed_at = timezone.now()
        self.last_changed_by = approver
        self.change_reason = reason or self.change_reason
        self.save()


class SmsProvider(models.TextChoices):
    ENV = "env", "Server environment (settings.SMS_BACKEND)"
    TWILIO = "twilio", "Twilio"
    VONAGE = "vonage", "Vonage (Nexmo)"
    CONSOLE = "console", "Console (development)"
    DUMMY = "dummy", "Dummy (tests)"
    UNCONFIGURED = "unconfigured", "Unconfigured (fail loudly)"


class ProviderConfig(BaseModel):
    """Singleton mail/SMS provider configuration, managed in /cpanel.

    Non-secret fields are plain; credentials are Fernet-encrypted at rest
    (EncryptedCharField) and are never returned by the API - responses carry
    only *_configured booleans. Blank secret on update means "keep the
    saved value"; explicit clear flags wipe it. Effective-backend selection
    still honours PlatformSetting `email.backend` / `sms.backend` and then
    server env; this row supplies the provider endpoints and credentials.
    """

    smtp_host = models.CharField(max_length=255, blank=True, default="")
    smtp_port = models.PositiveIntegerField(default=587)
    smtp_username = models.CharField(max_length=255, blank=True, default="")
    smtp_password = EncryptedCharField()
    smtp_use_tls = models.BooleanField(default=True)
    smtp_use_ssl = models.BooleanField(default=False)
    email_from_address = models.CharField(max_length=254, blank=True, default="")

    sms_provider = models.CharField(max_length=16, choices=SmsProvider.choices, default=SmsProvider.ENV)
    # Twilio Account SID / Vonage API key (identifier, not a secret).
    sms_account_id = models.CharField(max_length=128, blank=True, default="")
    # Twilio Auth Token / Vonage API secret.
    sms_auth_secret = EncryptedCharField()
    # Twilio From number / Vonage sender ID.
    sms_from_number = models.CharField(max_length=64, blank=True, default="")

    # --- Fystack custody -----------------------------------------------------
    # Blank fields fall back to server env (settings.FYSTACK); panel values
    # override at runtime via apps.wallets.fystack.effective_fystack_config.
    fystack_base_url = models.CharField(max_length=255, blank=True, default="")
    fystack_api_key = EncryptedCharField()
    fystack_api_secret = EncryptedCharField()
    # Ed25519 public key (hex) for webhook verification; public, stored plain.
    fystack_webhook_public_key = models.CharField(max_length=128, blank=True, default="")
    fystack_treasury_wallet_id = models.CharField(max_length=64, blank=True, default="")
    fystack_sweep_task_id = models.CharField(max_length=64, blank=True, default="")
    fystack_user_wallet_type = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"ProviderConfig(sms={self.sms_provider}, smtp_host={self.smtp_host or '—'})"

    def save(self, *args, **kwargs):
        # Singleton by convention: a new row replaces any existing one.
        if self._state.adding:
            type(self).objects.all().delete()
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls) -> "ProviderConfig":
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj


class StaffActionCategory(models.TextChoices):
    COMPLIANCE = "compliance", "Compliance decision"
    CUSTODY = "custody", "Custody / withdrawal action"
    LEDGER = "ledger", "Ledger adjustment"
    FLEET = "fleet", "Fleet operation"
    COMMERCE = "commerce", "Order or promotion change"
    ACCOUNT = "account", "Customer account change"
    CONFIG = "config", "Platform configuration change"
    SECURITY = "security", "Security response"


class StaffAction(BaseModel):
    """Append-only audit of privileged staff operations."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="staff_actions"
    )
    category = models.CharField(max_length=16, choices=StaffActionCategory.choices, db_index=True)
    action = models.CharField(max_length=90, db_index=True, help_text="e.g. withdrawal.approve, ledger.adjust, tier.override")
    description = models.CharField(max_length=512, blank=True, default="")

    target_model = models.CharField(max_length=64, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="staff_actions_on_me"
    )

    before_state = models.JSONField(default=dict, blank=True)
    after_state = models.JSONField(default=dict, blank=True)

    # Dual authorisation. For actions that move customer money or change a
    # control that governs money movement, the requester and approver must be
    # different people - recorded here rather than asserted.
    requires_approval = models.BooleanField(default=False)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="approved_staff_actions"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_reason = models.CharField(max_length=255, blank=True, default="")

    reason = models.TextField(blank=True, default="", help_text="Why this action was taken. Mandatory for sensitive actions.")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default="")
    performed_at = models.DateTimeField(default=timezone.now, db_index=True)
    eur_impact = FiatAmountField(default=0, help_text="Value affected, where quantifiable.")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(approved_by=models.F("actor")),
                name="staff_action_approver_differs_from_actor",
            ),
        ]
        indexes = [
            models.Index(fields=["category", "action", "-performed_at"], name="staffaction_lookup_idx"),
            models.Index(fields=["target_model", "target_id"], name="staffaction_target_idx"),
        ]
        ordering = ("-performed_at",)

    def __str__(self) -> str:
        return f"{self.action} by {self.actor_id} @ {self.performed_at:%Y-%m-%d %H:%M}"


class PlatformAnnouncement(BaseModel):
    """Operational notices shown in the dashboard.

    Used for the disclosures that honesty about variable yields requires:
    maintenance that will reduce output, a shortfall that reduced payouts, a
    chain upgrade that pauses deposits. Customers must be told before an event
    affects their earnings, not after they notice.
    """

    title = models.CharField(max_length=190)
    body = models.TextField()
    severity = models.CharField(
        max_length=16,
        choices=(("info", "Info"), ("warning", "Warning"), ("critical", "Critical"), ("earnings_impact", "Earnings impact")),
        default="info",
    )
    audience = models.CharField(
        max_length=16, default="all",
        help_text="all, tier0, verified, renters, affected_by_epoch.",
    )
    affected_algorithm = models.CharField(max_length=32, blank=True, default="")
    publish_from = models.DateTimeField(default=timezone.now, db_index=True)
    publish_until = models.DateTimeField(null=True, blank=True)
    is_published = models.BooleanField(default=False, db_index=True)
    pinned = models.BooleanField(default=False)
    requires_acknowledgement = models.BooleanField(
        default=False, help_text="Users must dismiss it before continuing - for earnings-affecting notices."
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="announcements"
    )

    class Meta:
        ordering = ("-pinned", "-publish_from")

    def __str__(self) -> str:
        return f"[{self.severity}] {self.title}"

    @property
    def is_live(self) -> bool:
        now = timezone.now()
        if not self.is_published or now < self.publish_from:
            return False
        return not (self.publish_until and now > self.publish_until)


class AcknowledgedAnnouncement(BaseModel):
    """Per-user acknowledgement of a notice requiring it."""

    announcement = models.ForeignKey(
        PlatformAnnouncement, on_delete=models.CASCADE, related_name="acknowledgements"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="acknowledged_announcements")
    acknowledged_at = models.DateTimeField(default=timezone.now)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["announcement", "user"], name="uniq_announcement_acknowledgement"),
        ]
        ordering = ("-acknowledged_at",)
