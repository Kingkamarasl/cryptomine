"""Signals for account lifecycle events.

`accounts` sits below `kyc` in the dependency order, so it must not import kyc
models. These two signals invert the dependency: accounts announces what
happened, and `kyc` connects receivers that create consent records and
re-evaluate the verification tier.
"""
from django.db.models.signals import post_save
from django.dispatch import Signal, receiver

from .models import User, UserPreference

# Sent after a User row is first created by the registration flow.
# Provides: user, request_ip, marketing_consent, tos_version, privacy_version.
user_registered = Signal()

# Sent whenever something that affects tier eligibility changes: email verified,
# phone verified, password changed, or a KYC case decided.
# Provides: user, reason.
user_verification_changed = Signal()

# Sent when marketing consent is granted or withdrawn. The kyc app owns the
# `ProcessingConsent` record, so it connects the receiver; GDPR Art. 7(1)
# requires the operator to demonstrate consent was given, and withdrawal must be
# as evidenced as grant.
# Provides: user, granted.
marketing_consent_changed = Signal()


@receiver(post_save, sender=User)
def ensure_user_preference(sender, instance: User, created: bool, **kwargs) -> None:
    """Every user gets a preference row so the dashboard never null-checks."""
    if created:
        UserPreference.objects.get_or_create(user=instance)
