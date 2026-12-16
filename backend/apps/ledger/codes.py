"""Account code conventions.

Codes are the human-readable natural key on `Account`. Keeping their shape in
one place means a trial balance can be grouped by prefix without joins, and a
typo cannot create a duplicate orphan account.

**Codes use the asset slug, never the symbol.** `USDT` exists on both Ethereum
and Tron; keying accounts by symbol would merge two balances that are not
fungible without a bridging transaction, and a customer's ERC-20 USDT would
silently pay for a TRC-20 withdrawal.
"""
import uuid


def user_account_code(user_id: uuid.UUID | str, asset_slug: str) -> str:
    """Customer custodial balance. A LIABILITY: funds we hold are funds we owe."""
    return f"user:{user_id}:{asset_slug}"


def sandbox_account_code(user_id: uuid.UUID | str, asset_slug: str) -> str:
    """Explore-mode demo balance.

    A separate namespace, never commingled with custodial accounts, so a bug in
    the demo path cannot create a claim on real funds.
    """
    return f"sandbox:{user_id}:{asset_slug}"


def treasury_code(asset_slug: str) -> str:
    """Hot wallet / consolidated treasury holding."""
    return f"platform:treasury:{asset_slug}"


def cold_storage_code(asset_slug: str) -> str:
    return f"platform:cold:{asset_slug}"


def escrow_code(asset_slug: str) -> str:
    """In-flight funds: deposits detected but not confirmed, withdrawals signed
    but not yet broadcast."""
    return f"platform:escrow:{asset_slug}"


def withdrawal_payable_code(asset_slug: str) -> str:
    """Funds held for an approved-but-not-yet-broadcast customer withdrawal.

    A LIABILITY, not an asset: the customer's balance has been debited, but the
    platform still owes the recipient until the transaction is signed. Posting
    the hold against a liability keeps assets unchanged while the money is still
    in custody.
    """
    return f"platform:withdrawal-payable:{asset_slug}"


def reward_pool_code(asset_slug: str) -> str:
    """Mined by the fleet but not yet allocated to customers."""
    return f"platform:reward-pool:{asset_slug}"


def suspense_code(asset_slug: str) -> str:
    """Unmatched items awaiting investigation."""
    return f"platform:suspense:{asset_slug}"


def revenue_code(stream: str, asset_slug: str) -> str:
    """Platform income, denominated in the asset actually received.

    `stream` is e.g. mining-fee, rental-fee, withdrawal-fee. EUR valuation lives
    on the journal entry's `eur_value`, not on a separate fiat account, so the
    books stay balanced per asset without inventing FX lines.
    """
    return f"revenue:{stream}:{asset_slug}"


def cost_code(stream: str, asset_slug: str) -> str:
    """Platform cost. `stream` is e.g. electricity, pool-fee, gas."""
    return f"cost:{stream}:{asset_slug}"


# Revenue and cost streams seeded at bootstrap.
REVENUE_STREAMS = ("mining-fee", "rental-fee", "withdrawal-fee")
COST_STREAMS = ("electricity", "pool-fee")
