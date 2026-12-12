"""Serializers for the customer custody surface."""
from decimal import Decimal

from rest_framework import serializers

from apps.common.formatting import format_decimal
from apps.pricing.serializers import AssetSerializer

from .models import Deposit, DepositAddress, Withdrawal, WithdrawalAddress


class DepositAddressSerializer(serializers.ModelSerializer):
    asset = AssetSerializer(read_only=True)
    total_received = serializers.SerializerMethodField()

    class Meta:
        model = DepositAddress
        fields = (
            "id",
            "asset",
            "address",
            "address_type",
            "qr_code_url",
            "is_primary",
            "is_active",
            "first_used_at",
            "total_deposits",
            "total_received",
            "created_at",
        )

    def get_total_received(self, address: DepositAddress) -> str:
        return format_decimal(address.total_received)


class DepositAddressRequestSerializer(serializers.Serializer):
    asset = serializers.SlugField(max_length=64)


class DepositSerializer(serializers.ModelSerializer):
    asset = AssetSerializer(read_only=True)
    amount = serializers.SerializerMethodField()
    explorer_url = serializers.CharField(read_only=True)

    class Meta:
        model = Deposit
        fields = (
            "id",
            "asset",
            "tx_hash",
            "tx_index",
            "amount",
            "confirmations",
            "confirmations_required",
            "status",
            "first_seen_at",
            "confirmed_at",
            "credited_at",
            "explorer_url",
        )

    def get_amount(self, deposit: Deposit) -> str:
        return format_decimal(deposit.amount)


class WithdrawalAddressSerializer(serializers.ModelSerializer):
    asset = AssetSerializer(read_only=True)
    is_usable = serializers.BooleanField(read_only=True)

    class Meta:
        model = WithdrawalAddress
        fields = (
            "id",
            "asset",
            "address",
            "label",
            "is_whitelisted",
            "is_active",
            "is_usable",
            "added_at",
            "cooldown_until",
            "last_used_at",
            "created_at",
        )


class WithdrawalAddressRequestSerializer(serializers.Serializer):
    asset = serializers.SlugField(max_length=64)
    address = serializers.CharField(max_length=190, trim_whitespace=True)
    label = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")


class WithdrawalRequestSerializer(serializers.Serializer):
    asset = serializers.SlugField(max_length=64)
    amount = serializers.DecimalField(
        max_digits=38,
        decimal_places=18,
        min_value=Decimal("0.000000000000000001"),
    )
    address = serializers.CharField(max_length=190, trim_whitespace=True)

    # Captured with the request, before any broadcast, for Regulation (EU)
    # 2023/1113. Only required once the transfer crosses the EUR threshold.
    beneficiary_name = serializers.CharField(max_length=190, required=False, allow_blank=True, default="")
    beneficiary_country = serializers.RegexField(
        r"^[A-Za-z]{2}$", required=False, allow_blank=True, default=""
    )
    beneficiary_address = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    beneficiary_is_self_hosted = serializers.BooleanField(required=False, default=True)
    beneficiary_vasp_name = serializers.CharField(max_length=190, required=False, allow_blank=True, default="")
    beneficiary_vasp_lei = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    beneficiary_vasp_jurisdiction = serializers.RegexField(
        r"^[A-Za-z]{2}$", required=False, allow_blank=True, default=""
    )
    transfer_purpose = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")


class WithdrawalSerializer(serializers.ModelSerializer):
    asset = AssetSerializer(read_only=True)
    amount = serializers.SerializerMethodField()
    network_fee = serializers.SerializerMethodField()
    platform_fee = serializers.SerializerMethodField()
    total_debited = serializers.SerializerMethodField()
    eur_value = serializers.SerializerMethodField()
    explorer_url = serializers.CharField(read_only=True)

    class Meta:
        model = Withdrawal
        fields = (
            "id",
            "asset",
            "destination_address",
            "address_type",
            "amount",
            "network_fee",
            "platform_fee",
            "total_debited",
            "eur_value",
            "status",
            "travel_rule_required",
            "requires_manual_approval",
            "fystack_withdrawal_id",
            "tx_hash",
            "explorer_url",
            "rejection_reason",
            "requested_at",
            "approved_at",
            "broadcast_at",
            "confirmed_at",
            "created_at",
        )

    def get_amount(self, withdrawal: Withdrawal) -> str:
        return format_decimal(withdrawal.amount)

    def get_network_fee(self, withdrawal: Withdrawal) -> str:
        return format_decimal(withdrawal.network_fee)

    def get_platform_fee(self, withdrawal: Withdrawal) -> str:
        return format_decimal(withdrawal.platform_fee)

    def get_total_debited(self, withdrawal: Withdrawal) -> str:
        return format_decimal(withdrawal.total_debited)

    def get_eur_value(self, withdrawal: Withdrawal) -> str:
        return format_decimal(withdrawal.eur_value)
