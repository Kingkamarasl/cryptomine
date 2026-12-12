"""Tests for account tiers, onboarding gating and input validators."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.utils import IntegrityError
from django.test import TestCase

from apps.accounts.models import KycTier, TierLimit, User, UserPreference, UserStatus
from apps.common.validators import validate_address_for_chain, validate_e164_phone
from apps.pricing.models import Asset


class UserModelTests(TestCase):
    def test_email_is_normalised_to_lowercase(self):
        user = User.objects.create_user(email="MixedCase@Example.COM", password="test-password-123")
        self.assertEqual(user.email, "mixedcase@example.com")

    def test_direct_construction_also_normalises_email(self):
        """The admin and fixtures bypass the manager; save() must still normalise."""
        user = User(email="Direct@Example.com")
        user.set_password("test-password-123")
        user.save()
        self.assertEqual(user.email, "direct@example.com")

    def test_duplicate_email_differing_only_in_case_is_rejected(self):
        User.objects.create_user(email="dupe@example.com", password="test-password-123")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user(email="DUPE@example.com", password="test-password-123")

    def test_referral_code_is_generated(self):
        user = User.objects.create_user(email="ref@example.com", password="test-password-123")
        self.assertTrue(user.referral_code)
        self.assertEqual(len(user.referral_code), 8)

    def test_preference_row_is_created_with_the_user(self):
        user = User.objects.create_user(email="pref@example.com", password="test-password-123")
        self.assertTrue(UserPreference.objects.filter(user=user).exists())


class TierGatingTests(TestCase):
    """Tier 0 is the explore tier: browsable, but no money can move."""

    def setUp(self):
        self.user = User.objects.create_user(email="explore@example.com", password="test-password-123")

    def test_new_user_starts_at_tier_zero_and_exploring(self):
        self.assertEqual(self.user.kyc_tier, KycTier.TIER_0)
        self.assertTrue(self.user.is_exploring)

    def test_tier_zero_cannot_transact_rent_or_withdraw(self):
        self.user.status = UserStatus.ACTIVE
        self.assertFalse(self.user.can_rent)
        self.assertFalse(self.user.can_withdraw)

    def test_tier_one_can_rent_but_not_withdraw(self):
        self.user.status = UserStatus.ACTIVE
        self.user.kyc_tier = KycTier.TIER_1
        self.assertTrue(self.user.can_rent)
        self.assertFalse(self.user.can_withdraw, "Withdrawals require tier 2 CDD under MiCA/AMLR")

    def test_tier_two_can_withdraw(self):
        self.user.status = UserStatus.ACTIVE
        self.user.kyc_tier = KycTier.TIER_2
        self.assertTrue(self.user.can_withdraw)

    def test_withdrawal_lock_blocks_even_a_verified_user(self):
        from datetime import timedelta

        from django.utils import timezone

        self.user.status = UserStatus.ACTIVE
        self.user.kyc_tier = KycTier.TIER_2
        self.user.withdrawal_lock_until = timezone.now() + timedelta(hours=24)
        self.assertFalse(self.user.can_withdraw)

    def test_suspended_user_cannot_transact(self):
        self.user.status = UserStatus.SUSPENDED
        self.user.kyc_tier = KycTier.TIER_2
        self.assertFalse(self.user.can_withdraw)


class SeededTierLimitTests(TestCase):
    def test_all_four_tiers_are_seeded(self):
        self.assertEqual(TierLimit.objects.count(), 4)

    def test_explore_tier_has_no_deposit_allowance(self):
        tier0 = TierLimit.objects.get(tier=0)
        self.assertEqual(tier0.deposit_cap_eur, 0)
        self.assertFalse(tier0.rent_enabled)
        self.assertFalse(tier0.withdraw_enabled)

    def test_verified_tier_unlocks_withdrawals(self):
        tier2 = TierLimit.objects.get(tier=2)
        self.assertTrue(tier2.withdraw_enabled)
        self.assertTrue(tier2.requires_identity_document)
        self.assertTrue(tier2.requires_liveness_check)

    def test_limits_increase_monotonically_with_tier(self):
        """A higher tier must never be more restrictive than a lower one."""
        caps = [TierLimit.objects.get(tier=t).daily_withdraw_limit_eur for t in (1, 2, 3)]
        self.assertLessEqual(caps[0], caps[1])
        self.assertIsNone(caps[2], "Tier 3 should be unlimited")


class AssetCatalogueTests(TestCase):
    def test_same_symbol_on_different_chains_are_distinct_assets(self):
        """USDT on Ethereum and USDT on Tron must not share an account."""
        self.assertEqual(Asset.objects.filter(symbol="USDT").count(), 2)
        evm = Asset.objects.get(symbol="USDT", chain="evm")
        tron = Asset.objects.get(symbol="USDT", chain="tron")
        self.assertNotEqual(evm.slug, tron.slug)
        self.assertNotEqual(evm.confirmations_required, tron.confirmations_required)

    def test_duplicate_symbol_chain_pair_is_rejected(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Asset.objects.create(symbol="BTC", chain="btc", name="Duplicate", slug="duplicate-btc", decimals=8)

    def test_native_asset_may_not_have_a_contract_address(self):
        asset = Asset(
            symbol="ETH", chain="evm", name="Bad", slug="bad-eth", decimals=18,
            is_native=True, contract_address="0x1234",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            asset.save()

    def test_smallest_unit_matches_decimals(self):
        from decimal import Decimal

        btc = Asset.objects.get(slug="bitcoin-btc")
        usdt = Asset.objects.get(slug="usdt-tron")
        self.assertEqual(btc.smallest_unit, Decimal("0.00000001"))
        self.assertEqual(usdt.smallest_unit, Decimal("0.000001"))


class ValidatorTests(TestCase):
    def test_burn_address_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_address_for_chain("evm", "0x000000000000000000000000000000000000dEaD")

    def test_null_address_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_address_for_chain("evm", "0x0000000000000000000000000000000000000000")

    def test_valid_evm_address_passes(self):
        validate_address_for_chain("evm", "0xb71e841C003735F58f7A264c92DcDE6E6b9d6e4e")

    def test_malformed_address_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_address_for_chain("evm", "not-an-address")

    def test_unknown_chain_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_address_for_chain("doge", "D1234567890")

    def test_valid_bech32_address_passes(self):
        validate_address_for_chain("btc", "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4")

    def test_valid_tron_address_passes(self):
        validate_address_for_chain("tron", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t")

    def test_phone_requires_e164(self):
        with self.assertRaises(ValidationError):
            validate_e164_phone("0851234567")
        validate_e164_phone("+353851234567")
