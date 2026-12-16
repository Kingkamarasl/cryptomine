"""Seed verification tier limits.

Tier 0 is the explore tier: no identity data collected, no money can move, but
the whole product is browsable. That is what makes "skip the deposit and look
around first" possible without weakening anything - a tier-0 account has no
ability to rent, deposit or withdraw, so there is no compliance exposure in
letting someone in.

Caps are EUR because the operator's home jurisdiction is EU/UK and the AMLR
thresholds are denominated in euro. NULL means unlimited.
"""
from django.db import migrations

TIERS = [
    {
        "tier": 0,
        "label": "Explore",
        "description": (
            "Browse the catalogue and run a sandbox miner with simulated numbers. "
            "No identity data is collected at this tier and no real funds can move."
        ),
        "deposit_cap_eur": 0,
        "single_withdraw_limit_eur": 0,
        "daily_withdraw_limit_eur": 0,
        "monthly_withdraw_limit_eur": 0,
        "rent_enabled": False,
        "withdraw_enabled": False,
        "upgrade_enabled": False,
        "requires_email_verification": False,
        "requires_phone_verification": False,
        "requires_identity_document": False,
        "requires_liveness_check": False,
        "requires_proof_of_address": False,
        "requires_source_of_funds": False,
        "requires_enhanced_due_diligence": False,
    },
    {
        "tier": 1,
        "label": "Basic",
        "description": "Email and phone verified. Small deposits permitted; no withdrawals until tier 2.",
        "deposit_cap_eur": 1000,
        "single_withdraw_limit_eur": 0,
        "daily_withdraw_limit_eur": 0,
        "monthly_withdraw_limit_eur": 0,
        "rent_enabled": True,
        "withdraw_enabled": False,
        "upgrade_enabled": True,
        "requires_email_verification": True,
        "requires_phone_verification": True,
        "requires_identity_document": False,
        "requires_liveness_check": False,
        "requires_proof_of_address": False,
        "requires_source_of_funds": False,
        "requires_enhanced_due_diligence": False,
    },
    {
        "tier": 2,
        "label": "Verified",
        "description": "Standard customer due diligence complete. Withdrawals unlocked.",
        "deposit_cap_eur": None,
        "single_withdraw_limit_eur": 10000,
        "daily_withdraw_limit_eur": 15000,
        "monthly_withdraw_limit_eur": 50000,
        "rent_enabled": True,
        "withdraw_enabled": True,
        "upgrade_enabled": True,
        "requires_email_verification": True,
        "requires_phone_verification": True,
        "requires_identity_document": True,
        "requires_liveness_check": True,
        "requires_proof_of_address": False,
        "requires_source_of_funds": False,
        "requires_enhanced_due_diligence": False,
    },
    {
        "tier": 3,
        "label": "Enhanced",
        "description": "Enhanced due diligence. Required for high-value customers and PEPs.",
        "deposit_cap_eur": None,
        "single_withdraw_limit_eur": None,
        "daily_withdraw_limit_eur": None,
        "monthly_withdraw_limit_eur": None,
        "rent_enabled": True,
        "withdraw_enabled": True,
        "upgrade_enabled": True,
        "requires_email_verification": True,
        "requires_phone_verification": True,
        "requires_identity_document": True,
        "requires_liveness_check": True,
        "requires_proof_of_address": True,
        "requires_source_of_funds": True,
        "requires_enhanced_due_diligence": True,
    },
]


def seed_tiers(apps, schema_editor):
    TierLimit = apps.get_model("accounts", "TierLimit")
    for data in TIERS:
        TierLimit.objects.update_or_create(tier=data["tier"], defaults={**data, "is_active": True})


def unseed_tiers(apps, schema_editor):
    TierLimit = apps.get_model("accounts", "TierLimit")
    TierLimit.objects.filter(tier__in=[t["tier"] for t in TIERS]).delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]

    operations = [migrations.RunPython(seed_tiers, unseed_tiers)]
