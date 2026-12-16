"""Seed the initial asset catalogue.

Only assets Fystack can actually generate deposit addresses for: EVM, Solana,
Tron and Bitcoin address types. Adding an asset here without a matching
`fystack_asset_id` leaves it non-depositable, which is the correct and safe
default - the asset-sync task fills that field in once configured.
"""
from django.db import migrations

ASSETS = [
    {
        "symbol": "BTC",
        "chain": "btc",
        "name": "Bitcoin",
        "slug": "bitcoin-btc",
        "decimals": 8,
        "is_native": True,
        "contract_address": "",
        "confirmations_required": 2,
        "min_deposit_credit": "0.00001",
        "dust_threshold": "0.00000546",
        "min_withdrawal": "0.0005",
        "withdrawal_fee_flat": "0.0002",
        "withdrawal_fee_bps": 0,
        "reward_asset": True,
        "rent_payment_enabled": True,
        "explorer_tx_url_template": "https://mempool.space/tx/{tx_hash}",
        "sort_order": 10,
    },
    {
        "symbol": "ETH",
        "chain": "evm",
        "name": "Ether",
        "slug": "ether-evm",
        "decimals": 18,
        "is_native": True,
        "contract_address": "",
        "confirmations_required": 12,
        "min_deposit_credit": "0.0001",
        "dust_threshold": "0.00001",
        "min_withdrawal": "0.005",
        "withdrawal_fee_flat": "0.0015",
        "withdrawal_fee_bps": 0,
        "reward_asset": False,
        "rent_payment_enabled": True,
        "explorer_tx_url_template": "https://etherscan.io/tx/{tx_hash}",
        "sort_order": 20,
    },
    {
        # Tether on Ethereum. Highest fee of the three USDT variants, which is
        # exactly why the Tron listing exists.
        "symbol": "USDT",
        "chain": "evm",
        "name": "Tether USD (ERC-20)",
        "slug": "usdt-evm",
        "decimals": 6,
        "is_native": False,
        "contract_address": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
        "confirmations_required": 12,
        "min_deposit_credit": "1",
        "dust_threshold": "0.1",
        "min_withdrawal": "10",
        "withdrawal_fee_flat": "5",
        "withdrawal_fee_bps": 0,
        "reward_asset": True,
        "rent_payment_enabled": True,
        "explorer_tx_url_template": "https://etherscan.io/tx/{tx_hash}",
        "sort_order": 30,
    },
    {
        # Tether on Tron. Cheap transfers make this the practical default for
        # rental payments and reward distribution.
        "symbol": "USDT",
        "chain": "tron",
        "name": "Tether USD (TRC-20)",
        "slug": "usdt-tron",
        "decimals": 6,
        "is_native": False,
        "contract_address": "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t",
        "confirmations_required": 19,
        "min_deposit_credit": "1",
        "dust_threshold": "0.1",
        "min_withdrawal": "10",
        "withdrawal_fee_flat": "1",
        "withdrawal_fee_bps": 0,
        "reward_asset": True,
        "rent_payment_enabled": True,
        "explorer_tx_url_template": "https://tronscan.org/#/transaction/{tx_hash}",
        "sort_order": 31,
    },
    {
        "symbol": "USDC",
        "chain": "evm",
        "name": "USD Coin (ERC-20)",
        "slug": "usdc-evm",
        "decimals": 6,
        "is_native": False,
        "contract_address": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
        "confirmations_required": 12,
        "min_deposit_credit": "1",
        "dust_threshold": "0.1",
        "min_withdrawal": "10",
        "withdrawal_fee_flat": "5",
        "withdrawal_fee_bps": 0,
        "reward_asset": False,
        "rent_payment_enabled": True,
        "explorer_tx_url_template": "https://etherscan.io/tx/{tx_hash}",
        "sort_order": 40,
    },
    {
        "symbol": "SOL",
        "chain": "sol",
        "name": "Solana",
        "slug": "solana-sol",
        "decimals": 9,
        "is_native": True,
        "contract_address": "",
        "confirmations_required": 32,
        "min_deposit_credit": "0.01",
        "dust_threshold": "0.001",
        "min_withdrawal": "0.05",
        "withdrawal_fee_flat": "0.01",
        "withdrawal_fee_bps": 0,
        "reward_asset": False,
        "rent_payment_enabled": False,
        "explorer_tx_url_template": "https://solscan.io/tx/{tx_hash}",
        "sort_order": 50,
    },
]


def seed_assets(apps, schema_editor):
    Asset = apps.get_model("pricing", "Asset")
    for data in ASSETS:
        Asset.objects.update_or_create(
            symbol=data["symbol"],
            chain=data["chain"],
            defaults={**data, "status": "enabled", "deposit_enabled": True, "withdraw_enabled": True},
        )


def unseed_assets(apps, schema_editor):
    Asset = apps.get_model("pricing", "Asset")
    Asset.objects.filter(slug__in=[a["slug"] for a in ASSETS]).delete()


class Migration(migrations.Migration):
    dependencies = [("pricing", "0001_initial")]

    operations = [migrations.RunPython(seed_assets, unseed_assets)]
