"""Ledger services.

Customer ledger accounts are created lazily and idempotently: a liability
account per enabled asset, keyed `user:<user_id>:<asset_slug>`. Creating them
eagerly at registration would force a Fystack-adjacent write into every signup,
so they are materialised the first time a customer asks for their balances.
"""

from django.db import transaction

from apps.pricing.models import Asset, AssetStatus

from .codes import user_account_code
from .models import Account, AccountStatus, AccountType, NormalBalance, OwnerType


@transaction.atomic
def ensure_user_account(user, asset: Asset) -> Account:
    """Return the customer's liability account for one asset, creating it once.

    Idempotent and safe to call for a disabled asset: a deposit that confirmed
    before delisting must still be creditable. A frozen or closed account is
    never silently reopened.
    """
    account, _created = Account.objects.get_or_create(
        code=user_account_code(user.id, asset.slug),
        defaults={
            "name": f"{user.email} {asset.symbol}",
            "account_type": AccountType.LIABILITY,
            "owner_type": OwnerType.USER,
            "normal_balance": NormalBalance.CREDIT,
            "owner_user": user,
            "asset": asset,
            "status": AccountStatus.ACTIVE,
            "enforce_non_negative": True,
            "allow_posting": True,
            "is_system": False,
        },
    )
    return account


@transaction.atomic
def ensure_user_accounts(user) -> list[Account]:
    """Ensure a custodial liability account exists for every enabled asset.

    Idempotent: missing rows are created, existing ones are left untouched - a
    frozen or closed account must not be silently reopened by a balance read.
    The code is the unique natural key, so concurrent calls cannot create
    duplicates. Returns the accounts in asset sort order.
    """
    return [
        ensure_user_account(user, asset)
        for asset in Asset.objects.filter(status=AssetStatus.ENABLED).order_by("sort_order", "slug")
    ]


def user_balances(user) -> list[Account]:
    """The customer's current custodial balances, one per asset.

    Balances are derived from posted lines via `balance_cached`, which is kept
    in sync by `JournalEntry.post()`. The sum of posted lines is the source of
    truth; a reconciliation task alerts on drift.
    """
    ensure_user_accounts(user)
    return list(
        Account.objects.filter(
            owner_user=user,
            account_type=AccountType.LIABILITY,
            status=AccountStatus.ACTIVE,
        )
        .select_related("asset")
        .order_by("asset__sort_order", "asset__slug")
    )
