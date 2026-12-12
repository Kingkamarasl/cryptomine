"""Seed the platform's own ledger accounts.

Customer accounts are created lazily on registration, but the platform side of
every entry has to exist first - a deposit credits the customer's liability
account and debits treasury, and the debit side cannot be created on the fly
without risking a race that silently mints funds.

Account codes are built with `apps.ledger.codes` rather than duplicating the
format strings here, so the seed cannot drift from what the services use.

Every account is denominated in one asset. Costs such as electricity are
recorded in the reward asset they were netted against, with the EUR value on
the journal entry; that keeps each entry balanced per asset without inventing
FX conversion legs.
"""
from django.db import migrations

from apps.ledger.codes import (
    COST_STREAMS,
    REVENUE_STREAMS,
    cold_storage_code,
    cost_code,
    escrow_code,
    revenue_code,
    reward_pool_code,
    suspense_code,
    treasury_code,
)

# (code builder, name template, account_type, owner_type, normal_balance)
PLATFORM_ACCOUNTS = [
    (treasury_code, "Treasury - {name}", "asset", "treasury", "debit"),
    (cold_storage_code, "Cold storage - {name}", "asset", "cold_storage", "debit"),
    (escrow_code, "Escrow (in-flight) - {name}", "asset", "escrow", "debit"),
    (reward_pool_code, "Undistributed mined rewards - {name}", "asset", "treasury", "debit"),
    (suspense_code, "Suspense / unmatched - {name}", "asset", "system", "debit"),
]


def seed_accounts(apps, schema_editor):
    Account = apps.get_model("ledger", "Account")
    Asset = apps.get_model("pricing", "Asset")

    for asset in Asset.objects.all():
        for builder, name_template, account_type, owner_type, normal_balance in PLATFORM_ACCOUNTS:
            Account.objects.update_or_create(
                code=builder(asset.slug),
                defaults={
                    "name": name_template.format(name=asset.name),
                    "account_type": account_type,
                    "owner_type": owner_type,
                    "normal_balance": normal_balance,
                    "asset": asset,
                    "owner_user": None,
                    "status": "active",
                    "enforce_non_negative": False,
                    "allow_posting": True,
                    "is_system": True,
                },
            )

        for stream in REVENUE_STREAMS:
            Account.objects.update_or_create(
                code=revenue_code(stream, asset.slug),
                defaults={
                    "name": f"Revenue - {stream.replace('-', ' ')} ({asset.symbol})",
                    "account_type": "income",
                    "owner_type": "revenue",
                    "normal_balance": "credit",
                    "asset": asset,
                    "owner_user": None,
                    "status": "active",
                    "enforce_non_negative": False,
                    "allow_posting": True,
                    "is_system": True,
                },
            )

        for stream in COST_STREAMS:
            Account.objects.update_or_create(
                code=cost_code(stream, asset.slug),
                defaults={
                    "name": f"Cost - {stream.replace('-', ' ')} ({asset.symbol})",
                    "account_type": "expense",
                    "owner_type": "cost",
                    "normal_balance": "debit",
                    "asset": asset,
                    "owner_user": None,
                    "status": "active",
                    "enforce_non_negative": False,
                    "allow_posting": True,
                    "is_system": True,
                },
            )


def unseed_accounts(apps, schema_editor):
    Account = apps.get_model("ledger", "Account")
    Account.objects.filter(is_system=True, owner_user__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("ledger", "0001_initial"),
        ("pricing", "0002_seed_assets"),
    ]

    operations = [migrations.RunPython(seed_accounts, unseed_accounts)]
