"""Seed the liability account that holds customer funds in an approved withdrawal.

A withdrawal request debits the customer's custodial balance immediately but the
coins have not left the platform yet. The credit side must therefore be a
liability - funds owed to the destination - not an asset account. Crediting
treasury at request time would understate assets before the chain transaction
exists; debiting escrow would overstate them. `platform:withdrawal-payable:<slug>`
is the correct counterparty until broadcast, when it is debited and treasury is
credited.

The account is seeded for every asset so the hold path never creates an account
containing a balance on the fly.
"""
from django.db import migrations

from apps.ledger.codes import withdrawal_payable_code


def seed_accounts(apps, schema_editor):
    Account = apps.get_model("ledger", "Account")
    Asset = apps.get_model("pricing", "Asset")

    for asset in Asset.objects.all():
        Account.objects.update_or_create(
            code=withdrawal_payable_code(asset.slug),
            defaults={
                "name": f"Withdrawal payable - {asset.name}",
                "account_type": "liability",
                "owner_type": "escrow",
                "normal_balance": "credit",
                "asset": asset,
                "owner_user": None,
                "status": "active",
                "enforce_non_negative": True,
                "allow_posting": True,
                "is_system": True,
            },
        )


def unseed_accounts(apps, schema_editor):
    Account = apps.get_model("ledger", "Account")
    Account.objects.filter(code__startswith="platform:withdrawal-payable:").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("ledger", "0002_seed_platform_accounts"),
    ]

    operations = [migrations.RunPython(seed_accounts, unseed_accounts)]
