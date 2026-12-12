"""Seed deterministic local users/cases for Playwright tests.

Local development databases only. It is idempotent and resets MFA/KYC
document state so browser tests can run repeatedly.

Hard guard: this script mints accounts with a known password and deletes
their TOTP devices, so it refuses to run unless DEBUG is on, the settings
module is not production, and the database is SQLite or a loopback host.
"""

import os
import sys
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth.models import Group  # noqa: E402
from django.db import connection  # noqa: E402
from django.utils import timezone  # noqa: E402

_db = connection.settings_dict
_db_engine = str(_db.get("ENGINE", ""))
_db_host = str(_db.get("HOST", ""))
if (
    not settings.DEBUG
    or "prod" in os.environ.get("DJANGO_SETTINGS_MODULE", "")
    or ("sqlite" not in _db_engine and _db_host not in ("", "localhost", "127.0.0.1", "::1"))
):
    raise SystemExit(
        "seed_e2e refused: it creates known-credential staff accounts and may "
        "only run against a local DEBUG database (SQLite or loopback)."
    )

from apps.accounts.models import TotpDevice, User, UserStatus  # noqa: E402
from apps.accrual.models import RewardProjection  # noqa: E402
from apps.kyc.models import (  # noqa: E402
    CaseStatus,
    CaseTier,
    DocumentType,
    IdentityDocument,
    VerificationCase,
)
from apps.miners.models import MinerSku, VirtualMiner, VirtualMinerStatus  # noqa: E402
from apps.pricing.models import Asset  # noqa: E402
from apps.wallets.models import (  # noqa: E402
    Withdrawal,
    WithdrawalAddress,
    WithdrawalStatus,
)

STAFF_EMAIL = "e2e-staff@example.com"
CUSTOMER_EMAIL = "e2e-customer@example.com"
# Overridable per CI run; the literal default is safe only because the guard
# above confines this script to local DEBUG databases.
PASSWORD = os.environ.get("E2E_SEED_PASSWORD", "E2e-password-2026!")


def reset_user(email: str, *, is_staff: bool = False) -> User:
    user, _created = User.objects.update_or_create(
        email=email,
        defaults={
            "first_name": "E2E",
            "last_name": "Staff" if is_staff else "Customer",
            "status": UserStatus.ACTIVE,
            "is_staff": is_staff,
            "is_superuser": False,
            "is_active": True,
            "mfa_enabled": False,
            "mfa_required": False,
            "withdrawal_lock_until": None,
        },
    )
    user.set_password(PASSWORD)
    user.save(update_fields=["password", "updated_at"])
    TotpDevice.objects.filter(user=user).delete()
    return user


def main() -> None:
    staff = reset_user(STAFF_EMAIL, is_staff=True)
    compliance, _ = Group.objects.get_or_create(name="compliance")
    staff.groups.clear()
    staff.groups.add(compliance)

    customer = reset_user(CUSTOMER_EMAIL)
    now = timezone.now()
    case = (
        VerificationCase.objects.filter(user=customer, tier=CaseTier.TIER_2)
        .order_by("-created_at")
        .first()
    )
    if case is None:
        case = VerificationCase.objects.create(user=customer, tier=CaseTier.TIER_2)
    case.status = CaseStatus.SUBMITTED
    case.legal_name = "E2E Customer"
    case.submitted_at = now
    case.review_due_at = now + timezone.timedelta(days=1)
    case.decided_at = None
    case.decided_by = None
    case.rejection_code = ""
    case.rejection_reason = ""
    case.edd_required = False
    case.is_pep = False
    case.risk_level = "low"
    case.save()

    document = (
        IdentityDocument.objects.filter(case=case, document_type=DocumentType.PASSPORT)
        .order_by("-created_at")
        .first()
    )
    if document is None:
        document = IdentityDocument.objects.create(
            case=case,
            user=customer,
            document_type=DocumentType.PASSPORT,
        )
    document.status = "pending"
    document.issuing_country = "IE"
    document.document_number_encrypted = "E2E123456"
    document.document_number_hash = "e" * 64
    document.full_name_on_document = "E2E Customer"
    document.reviewed_by = None
    document.reviewed_at = None
    document.rejection_reason = ""
    document.save()

    # A real hardware-backed SKU and an active contract let the browser test
    # verify the ASIC/GPU/CPU comparison and the customer's miner view.
    btc = Asset.objects.get(slug="bitcoin-btc")
    usdt = Asset.objects.get(slug="usdt-tron")
    sku, _created = MinerSku.objects.update_or_create(
        slug="e2e-antminer-s21",
        defaults={
            "name": "ASIC · Antminer S21 class",
            "tier_name": "ASIC",
            "description": "E2E ASIC contract modelled on a Bitmain Antminer S21.",
            "marketing_summary": "SHA-256 contract with real hardware-class metadata.",
            "hardware_class": "asic",
            "reference_hardware": "Bitmain Antminer S21",
            "algorithm": "sha256",
            "reward_asset": btc,
            "rental_asset": usdt,
            "base_hashrate_ths": Decimal("200"),
            "base_power_w": Decimal("3500"),
            "base_efficiency_jth": Decimal("17.5"),
            "rental_price": Decimal("250"),
            "billing_period": "month",
            "reward_mode": "pro_rata_actual",
            "platform_fee_bps": 1000,
            "total_supply": 10,
            "requires_kyc_tier": 1,
            "is_active": True,
            "specs": {
                "manufacturer": "Bitmain",
                "model": "Antminer S21",
                "cooling": "air",
                "noise_db": "~75 dB",
                "real_world_hashrate": "200 TH/s SHA-256",
            },
            "sort_order": 10,
        },
    )
    VirtualMiner.objects.update_or_create(
        user=customer,
        sku=sku,
        defaults={
            "name": "E2E ASIC contract",
            "status": VirtualMinerStatus.ACTIVE,
            "algorithm": "sha256",
            "reward_asset": btc,
            "base_hashrate_ths": Decimal("200"),
            "effective_hashrate_ths": Decimal("200"),
            "base_power_w": Decimal("3500"),
            "effective_power_w": Decimal("3500"),
            "effective_efficiency_jth": Decimal("17.5"),
            "uptime_pct": Decimal("99.100"),
            "provisioned_at": now,
            "started_at": now,
            "expires_at": now + timezone.timedelta(days=30),
        },
    )

    # A labelled projection lets the calculator and earnings screens show a
    # realised-history estimate for the seeded contract. The numbers are small
    # and internally consistent at a ~€90k BTC rate: gross - platform fee -
    # metered electricity = net. They are an estimate, not a promised yield.
    projection, _created = RewardProjection.objects.update_or_create(
        sku=sku,
        user=None,
        miner=None,
        asset=btc,
        hashrate_ths=Decimal("200"),
        defaults={
            "based_on_epochs": 7,
            "based_on_epoch": None,
            "window_start": now - timezone.timedelta(days=7),
            "window_end": now,
            "projected_daily_gross": Decimal("0.00011300"),
            "projected_daily_electricity": Decimal("4.26"),
            "projected_daily_platform_fee": Decimal("0.00001130"),
            "projected_daily_net": Decimal("0.00005437"),
            "projected_daily_net_eur": Decimal("4.89"),
            "min_daily_net": Decimal("0.00004630"),
            "max_daily_net": Decimal("0.00006210"),
            "stddev_daily_net": Decimal("0.00000480"),
            "confidence": "high",
            "computed_at": now,
            "is_stale": False,
            "assumptions": {
                "note": (
                    "Derived from 7 realised sha256 epochs on this SKU. Includes platform fee and "
                    "metered electricity. An estimate, not a guaranteed yield."
                ),
                "epoch_count": 7,
                "rate": "90000",
                "window_start": (now - timezone.timedelta(days=7)).isoformat(),
                "window_end": now.isoformat(),
                "hashrate_ths": "200",
                "electricity_eur_per_kwh": "0.0507",
                "uptime_pct": "99.1",
                "difficulty_trend": "flat",
            },
        },
    )

    # A pending withdrawal with a whitelisted address gives the compliance
    # console a stable row to inspect. The first approval is intentional: the
    # second-approver gate is asserted at the API level.
    address, _created = WithdrawalAddress.objects.update_or_create(
        user=customer,
        asset=btc,
        address="bc1qe2ecustomer000000000000000000000000000",
        defaults={
            "label": "E2E cold wallet",
            "is_whitelisted": True,
            "cooldown_until": None,
            "verified_at": now,
        },
    )
    withdrawal, _created = Withdrawal.objects.update_or_create(
        idempotency_key="e2e-withdrawal-pending",
        defaults={
            "user": customer,
            "asset": btc,
            "address": address,
            "destination_address": address.address,
            "address_type": "btc",
            "amount": Decimal("0.00100000"),
            "network_fee": Decimal("0.00005000"),
            "platform_fee": Decimal("0.00001000"),
            "total_debited": Decimal("0.00106000"),
            "eur_value": Decimal("60.00"),
            "status": WithdrawalStatus.PENDING_APPROVAL,
            "requested_at": now,
            "approved_at": None,
            "approved_by": None,
            "second_approved_at": None,
            "second_approved_by": None,
            "requires_manual_approval": True,
            "kyc_tier_at_request": 2,
            "risk_flags": [],
            "risk_score": 10,
            "requested_ip": "127.0.0.1",
            "travel_rule_required": False,
        },
    )

    print(
        f"Seeded E2E staff={staff.email} customer={customer.email} case={case.pk} "
        f"document={document.pk} sku={sku.pk} projection={projection.pk} withdrawal={withdrawal.pk}"
    )


if __name__ == "__main__":
    main()
