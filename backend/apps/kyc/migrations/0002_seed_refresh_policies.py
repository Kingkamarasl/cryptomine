"""Seed risk-based CDD refresh policies.

Periodic review frequency must scale with risk - that is an explicit AMLR
requirement, not a house preference. High-risk customers are re-verified
annually; low-risk every three years.
"""
from django.db import migrations

POLICIES = [
    {
        "risk_level": "low",
        "refresh_months": 36,
        "requires_new_document": True,
        "requires_new_liveness": False,
        "triggers_on_risk_change": True,
    },
    {
        "risk_level": "medium",
        "refresh_months": 24,
        "requires_new_document": True,
        "requires_new_liveness": True,
        "triggers_on_risk_change": True,
    },
    {
        "risk_level": "high",
        "refresh_months": 12,
        "requires_new_document": True,
        "requires_new_liveness": True,
        "triggers_on_risk_change": True,
    },
    {
        # Prohibited relationships are exited, not refreshed.
        "risk_level": "prohibited",
        "refresh_months": 1,
        "requires_new_document": True,
        "requires_new_liveness": True,
        "triggers_on_risk_change": True,
    },
]


def seed_policies(apps, schema_editor):
    Policy = apps.get_model("kyc", "KycRefreshPolicy")
    for data in POLICIES:
        Policy.objects.update_or_create(risk_level=data["risk_level"], defaults={**data, "is_active": True})


def unseed_policies(apps, schema_editor):
    Policy = apps.get_model("kyc", "KycRefreshPolicy")
    Policy.objects.filter(risk_level__in=[p["risk_level"] for p in POLICIES]).delete()


class Migration(migrations.Migration):
    dependencies = [("kyc", "0001_initial")]

    operations = [migrations.RunPython(seed_policies, unseed_policies)]
