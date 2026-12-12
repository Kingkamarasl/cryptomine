"""Asset definitions and price valuation.

Fystack supports four address types only - EVM, Solana, Tron and Bitcoin - so
an asset is the pair (symbol, chain). USDT on Tron and USDT on Ethereum are two
distinct rows with different deposit addresses, different confirmation counts
and different withdrawal fees. Collapsing them into one "USDT" is how platforms
end up crediting a deposit that arrived on a chain the user cannot withdraw from.

Prices exist for valuation and compliance thresholds, never for settlement.
Settlement is always in the asset itself.
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from apps.common.fields import FiatAmountField, UnsignedCryptoAmountField
from apps.common.models import BaseModel


class ChainType(models.TextChoices):
    """Address types Fystack can generate deposit addresses for."""

    EVM = "evm", "EVM (Ethereum, BNB, Polygon, Arbitrum, ...)"
    SOLANA = "sol", "Solana"
    TRON = "tron", "Tron"
    BITCOIN = "btc", "Bitcoin"


class AssetStatus(models.TextChoices):
    ENABLED = "enabled", "Enabled"
    DEPOSIT_ONLY = "deposit_only", "Deposits only"
    WITHDRAW_ONLY = "withdraw_only", "Withdrawals only"
    DELISTED = "delisted", "Delisted"
    MAINTENANCE = "maintenance", "Chain maintenance"


class Asset(BaseModel):
    symbol = models.CharField(
        max_length=16,
        db_index=True,
        help_text="Ticker as shown to users, e.g. BTC, USDT, ETH.",
    )
    chain = models.CharField(max_length=8, choices=ChainType.choices, db_index=True)
    name = models.CharField(max_length=128)
    slug = models.SlugField(max_length=64, unique=True, help_text="e.g. usdt-tron")

    decimals = models.PositiveSmallIntegerField(
        default=18,
        validators=[MinValueValidator(0), MaxValueValidator(36)],
        help_text="On-chain decimal places. 8 for BTC, 6 for most USDT, 18 for ERC-20.",
    )
    is_native = models.BooleanField(
        default=False,
        help_text="Native coin of the chain (ETH, SOL, TRX, BTC) vs a token on it.",
    )
    contract_address = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="Token contract, empty for native coins.",
    )

    # Link into Fystack. Populated by the asset-sync task from their catalogue;
    # required before a deposit address can be generated for this asset.
    fystack_asset_id = models.UUIDField(null=True, blank=True, db_index=True)

    status = models.CharField(max_length=16, choices=AssetStatus.choices, default=AssetStatus.ENABLED)
    deposit_enabled = models.BooleanField(default=True)
    withdraw_enabled = models.BooleanField(default=True)
    rent_payment_enabled = models.BooleanField(
        default=False,
        help_text="Users may pay for rentals and upgrades with this asset.",
    )
    reward_asset = models.BooleanField(
        default=False,
        help_text="Mining rewards are distributed in this asset.",
    )

    confirmations_required = models.PositiveSmallIntegerField(
        default=2,
        help_text="Confirmations before a deposit is credited. Higher for large chains reorg risk.",
    )
    # A deposit is only credited at or above this many confirmations AND this
    # amount; smaller amounts are flagged as dust rather than silently eaten by
    # the sweep's gas cost.
    min_deposit_credit = UnsignedCryptoAmountField(default=0)
    dust_threshold = UnsignedCryptoAmountField(default=0)

    min_withdrawal = UnsignedCryptoAmountField(default=0)
    max_withdrawal_per_day = UnsignedCryptoAmountField(default=0, help_text="0 means no per-day cap.")
    withdrawal_fee_flat = UnsignedCryptoAmountField(
        default=0, help_text="Fixed network cost passed on to the user."
    )
    withdrawal_fee_bps = models.PositiveIntegerField(default=0, help_text="Additional proportional fee, in bps.")

    # Fiat valuation is needed to apply the EUR-denominated AMLR travel-rule
    # threshold and MiCA transfer limits.
    reference_currency = models.CharField(max_length=3, default="EUR")
    last_known_rate = FiatAmountField(
        default=0,
        help_text="Denormalised latest rate in reference_currency. Read PriceQuote for history.",
    )
    last_rate_at = models.DateTimeField(null=True, blank=True)

    sort_order = models.PositiveSmallIntegerField(default=100)
    explorer_tx_url_template = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="e.g. https://mempool.space/tx/{tx_hash}",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["symbol", "chain"], name="uniq_asset_symbol_chain"),
            models.CheckConstraint(
                condition=models.Q(decimals__gte=0, decimals__lte=36),
                name="asset_decimals_in_range",
            ),
            models.CheckConstraint(
                condition=models.Q(is_native=False) | models.Q(contract_address=""),
                name="native_asset_has_no_contract",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "sort_order"], name="asset_status_order_idx"),
        ]
        ordering = ("sort_order", "symbol")

    def __str__(self) -> str:
        return f"{self.symbol} ({self.get_chain_display()})"

    @property
    def address_type(self) -> str:
        """The `address_type` value Fystack expects for this asset's chain."""
        return self.chain

    @property
    def smallest_unit(self):
        from decimal import Decimal

        return Decimal(1).scaleb(-self.decimals)

    def explorer_tx_url(self, tx_hash: str) -> str:
        if not self.explorer_tx_url_template:
            return ""
        return self.explorer_tx_url_template.format(tx_hash=tx_hash)


class FiatCurrency(models.TextChoices):
    EUR = "EUR", "Euro"
    GBP = "GBP", "Pound Sterling"
    USD = "USD", "US Dollar"


class PriceQuote(BaseModel):
    """Time series of asset prices against a fiat currency.

    Append-only. Historical rates must remain reproducible because a compliance
    decision (was this withdrawal over the EUR 1,000 travel-rule threshold?)
    has to be justifiable years later using the rate that applied at the time.
    """

    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="price_quotes")
    currency = models.CharField(max_length=3, choices=FiatCurrency.choices, default=FiatCurrency.EUR)
    rate = FiatAmountField(help_text="One unit of the asset, in `currency`.")
    source = models.CharField(max_length=64, help_text="Feed identifier, e.g. coingecko, kraken, internal.")
    captured_at = models.DateTimeField(default=timezone.now, db_index=True)
    is_stale_override = models.BooleanField(
        default=False,
        help_text="True when a manual rate was entered because feeds were unavailable.",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["asset", "currency", "source", "captured_at"],
                name="uniq_price_quote",
            ),
            models.CheckConstraint(condition=models.Q(rate__gte=0), name="price_rate_non_negative"),
        ]
        indexes = [
            models.Index(fields=["asset", "currency", "-captured_at"], name="price_latest_idx"),
        ]
        ordering = ("-captured_at",)

    def __str__(self) -> str:
        return f"{self.asset_id} {self.rate} {self.currency} @ {self.captured_at:%Y-%m-%d %H:%M}"
