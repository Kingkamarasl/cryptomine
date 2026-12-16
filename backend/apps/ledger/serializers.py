"""Serializers for the read-only ledger surface.

Balances and the statement are derived from posted journal lines; nothing here
moves money. Amounts are emitted as strings so 18-decimal crypto values round
trip exactly through JSON.
"""
from decimal import ROUND_HALF_UP, Decimal

from rest_framework import serializers

from apps.common.formatting import format_decimal
from apps.pricing.serializers import AssetSerializer

from .models import Account, NormalBalance

FIAT_PLACES = Decimal("0." + "0" * 8)
QUANT = Decimal("0." + "0" * 18)


class BalanceSerializer(serializers.Serializer):
    """One custodial balance per asset, in the account's normal-balance direction."""

    asset = AssetSerializer(read_only=True)
    available = serializers.SerializerMethodField()
    pending = serializers.SerializerMethodField()
    eur_value = serializers.SerializerMethodField()

    def get_available(self, account: Account) -> str:
        return format_decimal(account.balance_cached)

    def get_pending(self, account: Account) -> str:
        # Escrowed (pending) amounts arrive with deposits/withdrawals later in
        # milestone 3. Until then nothing is held in flight.
        return "0"

    def get_eur_value(self, account: Account) -> str:
        rate = account.asset.last_known_rate or 0
        value = (Decimal(account.balance_cached) * Decimal(rate)).quantize(
            FIAT_PLACES, rounding=ROUND_HALF_UP
        )
        return format_decimal(value)


class LedgerLineSerializer(serializers.Serializer):
    """One posted journal line affecting the customer's own accounts."""

    id = serializers.UUIDField()
    entry_type = serializers.CharField(source="entry.entry_type")
    description = serializers.CharField(source="entry.description")
    asset = AssetSerializer(read_only=True)
    amount = serializers.SerializerMethodField()
    eur_value = serializers.SerializerMethodField()
    posted_at = serializers.DateTimeField(source="entry.posted_at")
    status = serializers.CharField(source="entry.status")

    def get_amount(self, line) -> str:
        # Line amounts are debit-positive, but `balance_cached` (and the
        # sandbox figures the customer already sees) are held in the account's
        # normal-balance direction, so a credit on a credit-normal liability
        # account shows as positive money received.
        amount = Decimal(line.amount)
        if line.account.normal_balance == NormalBalance.CREDIT:
            amount = -amount
        return format_decimal(amount.quantize(QUANT))

    def get_eur_value(self, line) -> str:
        return format_decimal(line.entry.eur_value)
