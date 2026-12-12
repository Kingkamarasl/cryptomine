"""Seed the runtime controls the /cpanel Settings tab manages.

Values are defaults only: update_or_create keeps operator changes if the
migration is replayed from scratch in an existing database by hand.
"""

from django.db import migrations


SETTINGS = [
    {
        "key": "maintenance_mode",
        "value": "false",
        "value_type": "boolean",
        "category": "feature_flags",
        "description": "When on, registration, new orders and withdrawal requests are refused. Reads and staff operations continue.",
        "unit": "",
        "requires_dual_authorisation": False,
    },
    {
        "key": "registration_enabled",
        "value": "true",
        "value_type": "boolean",
        "category": "feature_flags",
        "description": "Allow new account registration.",
        "unit": "",
        "requires_dual_authorisation": False,
    },
    {
        "key": "travel_rule_threshold_eur",
        "value": "1000",
        "value_type": "integer",
        "category": "compliance",
        "description": "EUR value at or above which full travel-rule originator data is required before a withdrawal is broadcast.",
        "unit": "EUR",
        "requires_dual_authorisation": True,
    },
    {
        "key": "email.backend",
        "value": "",
        "value_type": "string",
        "category": "email",
        "description": "Mail backend: blank = server env, or console / smtp / locmem / dummy / filebased, or a full dotted path.",
        "unit": "",
        "requires_dual_authorisation": False,
    },
    {
        "key": "email.from_address",
        "value": "",
        "value_type": "string",
        "category": "email",
        "description": "Sender address for transactional mail. Blank = server env DEFAULT_FROM_EMAIL.",
        "unit": "",
        "requires_dual_authorisation": False,
    },
    {
        "key": "sms.backend",
        "value": "",
        "value_type": "string",
        "category": "sms",
        "description": "SMS backend: blank = server env, or console / dummy / unconfigured, or a full dotted path to an SmsBackend class.",
        "unit": "",
        "requires_dual_authorisation": False,
    },
    {
        "key": "sms.sender_id",
        "value": "",
        "value_type": "string",
        "category": "sms",
        "description": "Sender ID prefix on verification SMS. Blank = server env SMS_SENDER_ID.",
        "unit": "",
        "requires_dual_authorisation": False,
    },
]


def seed(apps, _schema_editor):
    PlatformSetting = apps.get_model("backoffice", "PlatformSetting")
    for row in SETTINGS:
        PlatformSetting.objects.update_or_create(key=row["key"], defaults=row)


def unseed(apps, _schema_editor):
    PlatformSetting = apps.get_model("backoffice", "PlatformSetting")
    PlatformSetting.objects.filter(key__in=[row["key"] for row in SETTINGS]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("backoffice", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
