"""Order lifecycle tests: creation, payment, cancellation, promotions.

Invariants checked throughout:
- Prices are snapshotted at order creation and never recomputed later.
- An `Idempotency-Key` replay returns the same order (no duplicate charge).
- Paying posts a balanced journal entry; overdrafts are rejected at post time.
- Cancelling a paid order reverses the ledger entry and restores the balance.
- Every order is scoped to its customer.
"""
from __future__ import annotations

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import User, UserStatus
from apps.fleet.models import Facility, FacilityStatus, MaintenanceWindow, MiningRig, RigStatus, RigTelemetry
from apps.ledger.models import Account, EntryLine, EntryStatus, EntryType, JournalEntry
from apps.ledger.services import ensure_user_account
from apps.miners.allocations import PhysicalCapacityError
from apps.miners.models import (
    HardwareModule,
    MinerRigAllocation,
    MinerRigAllocationStatus,
    MinerSku,
    VirtualMiner,
    VirtualMinerModule,
    VirtualMinerStatus,
)
from apps.miners.tasks import expire_virtual_miners
from apps.pricing.models import Asset

from .models import (
    DiscountType,
    Order,
    OrderPayment,
    OrderStatus,
    OrderType,
    Promotion,
    PromotionRedemption,
)
from .services import (
    CapacityExhaustedError,
    OrderCreationError,
    create_order,
    pay_order_with_balance,
)

PASSWORD = "test-password-123"


class OrderFixtureMixin:
    def _setUp_fixture(self, *, tier: int = 1, fund: str | None = "100"):
        self.user = User.objects.create_user(
            email="ada@example.com",
            password=PASSWORD,
            first_name="Ada",
            last_name="Lovelace",
            country_of_residence="IE",
        )
        self.user.status = UserStatus.ACTIVE
        self.user.kyc_tier = tier
        self.user.save()

        self.asset = Asset.objects.get(slug="usdt-tron")
        Asset.objects.filter(pk=self.asset.pk).update(
            rent_payment_enabled=True,
            last_known_rate=Decimal("1"),
        )
        self.asset.refresh_from_db()

        self.sku = MinerSku.objects.create(
            name="Starter Miner",
            slug="starter-miner",
            algorithm="sha256",
            reward_asset=self.asset,
            rental_asset=self.asset,
            base_hashrate_ths=Decimal("100"),
            base_power_w=Decimal("500"),
            rental_price=Decimal("50"),
            billing_period="month",
            min_term_periods=1,
            max_term_periods=12,
            total_supply=10,
            sold_count=0,
            requires_kyc_tier=1,
            is_active=True,
        )

        self.facility = Facility.objects.create(
            name="Test Mining Facility",
            code="TEST-01",
            country="IE",
            status=FacilityStatus.OPERATIONAL,
            capacity_kw=Decimal("100"),
            contracted_kw=Decimal("100"),
        )
        self.rig = MiningRig.objects.create(
            facility=self.facility,
            name="Test SHA256 Rig",
            serial_number="TEST-RIG-001",
            make="Test",
            model="Test ASIC",
            algorithm="sha256",
            nominal_hashrate_ths=Decimal("1000"),
            sellable_hashrate_ths=Decimal("1000"),
            power_draw_w=Decimal("3500"),
            efficiency_jth=Decimal("3.5"),
            status=RigStatus.ONLINE,
            is_sellable=True,
        )
        RigTelemetry.objects.create(
            rig=self.rig,
            hashrate_ths=Decimal("1000"),
            power_actual_w=Decimal("3500"),
            uptime_seconds=600,
            is_mining=True,
            source="rig_agent",
        )

        self.module = HardwareModule.objects.create(
            name="GPU Boost Mk I",
            slug="gpu-boost-mk-i",
            module_type="gpu",
            price_asset=self.asset,
            price=Decimal("25"),
            is_one_time_purchase=True,
            status="active",
        )
        self.module.compatible_skus.add(self.sku)

        if fund:
            self._fund(Decimal(fund))

    def _fund(self, amount: Decimal) -> JournalEntry:
        account = ensure_user_account(self.user, self.asset)
        treasury = Account.objects.get(code=f"platform:treasury:{self.asset.slug}")
        entry = JournalEntry.objects.create(
            entry_type=EntryType.DEPOSIT,
            idempotency_key=f"test-fund:{self.user.id}-{amount}",
            description="Test funding",
        )
        EntryLine.objects.create(entry=entry, account=treasury, asset=self.asset, amount=amount, sequence=0)
        EntryLine.objects.create(entry=entry, account=account, asset=self.asset, amount=-amount, sequence=1)
        entry.post()
        return entry

    def _balance(self) -> Decimal:
        return ensure_user_account(self.user, self.asset).balance_cached

    def _revenue(self) -> Decimal:
        return Account.objects.get(code=f"revenue:rental-fee:{self.asset.slug}").balance_cached


class OrderCreationTests(OrderFixtureMixin, TestCase):
    def setUp(self):
        self._setUp_fixture(tier=1)

    def test_create_rental_order_snapshots_price(self):
        order, created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1, request_ip=None,
        )

        self.assertTrue(created)
        self.assertEqual(order.status, OrderStatus.AWAITING_PAYMENT)
        self.assertEqual(order.subtotal, Decimal("50"))
        self.assertEqual(order.total_amount, Decimal("50"))
        self.assertEqual(order.pay_asset, self.asset)
        self.assertEqual(order.sku_snapshot["name"], "Starter Miner")
        self.assertEqual(Decimal(order.sku_snapshot["rental_price"]), Decimal("50"))
        self.assertIsNotNone(order.order_number)
        self.assertIsNotNone(order.idempotency_key)

    def test_rental_requires_online_sellable_physical_capacity(self):
        self.rig.status = RigStatus.OFFLINE
        self.rig.save(update_fields=["status", "updated_at"])
        with self.assertRaises(PhysicalCapacityError):
            create_order(self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(MinerRigAllocation.objects.count(), 0)

    def test_capacity_reservation_is_atomic_when_quantity_exceeds_fleet(self):
        self.rig.sellable_hashrate_ths = Decimal("150")
        self.rig.save(update_fields=["sellable_hashrate_ths", "updated_at"])
        with self.assertRaises(PhysicalCapacityError):
            create_order(self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=2)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(MinerRigAllocation.objects.count(), 0)

    def test_simulator_telemetry_never_counts_as_physical_availability(self):
        RigTelemetry.objects.filter(rig=self.rig, source="rig_agent").delete()
        RigTelemetry.objects.create(
            rig=self.rig,
            hashrate_ths=Decimal("1000"),
            power_actual_w=Decimal("3500"),
            uptime_seconds=600,
            is_mining=True,
            source="simulator",
        )
        with self.assertRaises(PhysicalCapacityError):
            create_order(self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1)

    def test_stale_real_telemetry_does_not_count_as_available_capacity(self):
        RigTelemetry.objects.filter(rig=self.rig, source="rig_agent").update(
            recorded_at=timezone.now() - datetime.timedelta(minutes=16)
        )
        with self.assertRaises(PhysicalCapacityError):
            create_order(self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1)

    def test_active_maintenance_window_excludes_rig(self):
        MaintenanceWindow.objects.create(
            rig=self.rig,
            reason="Scheduled service",
            category="planned",
            started_at=timezone.now() - datetime.timedelta(minutes=1),
        )
        with self.assertRaises(PhysicalCapacityError):
            create_order(self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1)

    def test_one_contract_can_be_backed_by_multiple_physical_rigs(self):
        self.rig.sellable_hashrate_ths = Decimal("50")
        self.rig.save(update_fields=["sellable_hashrate_ths", "updated_at"])
        RigTelemetry.objects.filter(rig=self.rig).update(hashrate_ths=Decimal("50"))
        second = MiningRig.objects.create(
            facility=self.facility,
            name="Second Test SHA256 Rig",
            serial_number="TEST-RIG-002",
            make="Test",
            model="Test ASIC",
            algorithm="sha256",
            nominal_hashrate_ths=Decimal("50"),
            sellable_hashrate_ths=Decimal("50"),
            power_draw_w=Decimal("175"),
            efficiency_jth=Decimal("3.5"),
            status=RigStatus.ONLINE,
            is_sellable=True,
        )
        RigTelemetry.objects.create(
            rig=second,
            hashrate_ths=Decimal("50"),
            power_actual_w=Decimal("175"),
            uptime_seconds=600,
            is_mining=True,
            source="rig_agent",
        )
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1,
        )
        rows = list(MinerRigAllocation.objects.filter(order=order).order_by("rig_id"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(sum((row.reserved_hashrate_ths for row in rows), Decimal("0")), Decimal("100"))

    def test_legacy_active_m2m_claim_blocks_unreconciled_rig(self):
        legacy = VirtualMiner.objects.create(
            user=self.user,
            sku=self.sku,
            algorithm="sha256",
            reward_asset=self.asset,
            base_hashrate_ths=Decimal("100"),
            effective_hashrate_ths=Decimal("100"),
            status=VirtualMinerStatus.ACTIVE,
            started_at=timezone.now(),
            expires_at=timezone.now() + datetime.timedelta(days=30),
        )
        legacy.allocated_rigs.add(self.rig)
        with self.assertRaises(PhysicalCapacityError):
            create_order(self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1)
        self.assertEqual(MinerRigAllocation.objects.count(), 0)

    def test_create_order_is_idempotent_on_replay(self):
        first, created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1, idempotency_key="idem-1",
        )
        second, created_again = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1, idempotency_key="idem-1",
        )

        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(MinerRigAllocation.objects.filter(order=first).count(), 1)

    def test_hashrate_upgrade_reserves_incremental_physical_capacity(self):
        self.module.hashrate_bonus_ths = Decimal("25")
        self.module.max_per_miner = 2
        self.module.save(update_fields=["hashrate_bonus_ths", "max_per_miner", "updated_at"])
        miner = VirtualMiner.objects.create(
            user=self.user,
            sku=self.sku,
            algorithm=self.sku.algorithm,
            reward_asset=self.sku.reward_asset,
            base_hashrate_ths=Decimal("100"),
            effective_hashrate_ths=Decimal("100"),
            status=VirtualMinerStatus.PROVISIONING,
            expires_at=timezone.now() + datetime.timedelta(days=30),
        )
        order, _created = create_order(
            self.user, OrderType.UPGRADE, module=self.module, miner=miner, quantity=2,
        )
        allocation = MinerRigAllocation.objects.get(order=order)
        self.assertEqual(allocation.status, MinerRigAllocationStatus.RESERVED)
        self.assertEqual(allocation.reserved_hashrate_ths, Decimal("50"))

    def test_upgrade_cannot_be_sold_without_incremental_fleet_capacity(self):
        self.module.hashrate_bonus_ths = Decimal("1001")
        self.module.save(update_fields=["hashrate_bonus_ths", "updated_at"])
        miner = VirtualMiner.objects.create(
            user=self.user,
            sku=self.sku,
            algorithm=self.sku.algorithm,
            reward_asset=self.sku.reward_asset,
            base_hashrate_ths=Decimal("100"),
            effective_hashrate_ths=Decimal("100"),
            status=VirtualMinerStatus.PROVISIONING,
            expires_at=timezone.now() + datetime.timedelta(days=30),
        )
        with self.assertRaises(PhysicalCapacityError):
            create_order(self.user, OrderType.UPGRADE, module=self.module, miner=miner, quantity=1)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(MinerRigAllocation.objects.count(), 0)

    def test_kyc_tier_too_low_cannot_rent(self):
        self.user.kyc_tier = 0
        self.user.save()
        sku = MinerSku.objects.create(
            name="Pro Miner", slug="pro-miner", algorithm="sha256",
            reward_asset=self.asset, rental_asset=self.asset,
            base_hashrate_ths=Decimal("200"),
            base_power_w=Decimal("1000"), rental_price=Decimal("200"),
            billing_period="month", min_term_periods=1, max_term_periods=12,
            total_supply=10, sold_count=0, requires_kyc_tier=2, is_active=True,
        )
        with self.assertRaises(OrderCreationError):
            create_order(self.user, OrderType.RENTAL, sku=sku, term_periods=1, quantity=1)

    def test_capacity_exhausted(self):
        self.sku.sold_count = self.sku.total_supply
        self.sku.save(update_fields=["sold_count"])
        with self.assertRaises(CapacityExhaustedError):
            create_order(self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1)

    def test_promotion_applies_discount(self):
        Promotion.objects.create(
            code="WELCOME10", name="Welcome 10%", discount_type=DiscountType.PERCENTAGE,
            discount_value=Decimal("10"), is_active=True,
            status="active", max_redemptions_per_user=1,
        )
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1, promotion_code="WELCOME10",
        )
        self.assertEqual(order.discount_amount, Decimal("5"))
        self.assertEqual(order.total_amount, Decimal("45"))
        self.assertEqual(order.promotion_code_snapshot, "WELCOME10")
        redemption = PromotionRedemption.objects.get(order=order)
        self.assertEqual(redemption.discount_applied, Decimal("5"))

    def test_top_up_order(self):
        order, _created = create_order(
            self.user, OrderType.TOP_UP, amount=Decimal("100"),
            pay_asset=self.asset, term_periods=1, quantity=1,
        )
        self.assertEqual(order.order_type, OrderType.TOP_UP)
        self.assertEqual(order.total_amount, Decimal("100"))
        self.assertEqual(order.pay_asset, self.asset)

    def test_upgrade_order(self):
        vm = VirtualMiner.objects.create(
            user=self.user, sku=self.sku, name="Ada's Miner",
            status=VirtualMinerStatus.PROVISIONING, algorithm="sha256",
            reward_asset=self.asset, base_hashrate_ths=Decimal("100"),
            effective_hashrate_ths=Decimal("100"),
            expires_at=timezone.now() + datetime.timedelta(days=30),
        )
        order, _created = create_order(
            self.user, OrderType.UPGRADE, module=self.module,
            miner=vm, term_periods=1, quantity=1,
        )
        self.assertEqual(order.order_type, OrderType.UPGRADE)
        self.assertEqual(order.total_amount, Decimal("25"))
        self.assertEqual(order.module_snapshot["name"], "GPU Boost Mk I")


class OrderApiTests(OrderFixtureMixin, APITestCase):
    def setUp(self):
        self._setUp_fixture(tier=1)
        self.client.force_authenticate(user=self.user)

    def _post_order(self, body: dict | None = None, *, key: str = "order-1"):
        return self.client.post(
            "/api/v1/orders/",
            body or {
                "order_type": "rental",
                "sku": self.sku.slug,
                "term_periods": 1,
                "quantity": 1,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get("/api/v1/orders/").status_code, status.HTTP_401_UNAUTHORIZED)

    def test_create_and_replay_are_idempotent(self):
        first = self._post_order()
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.content)
        order_id = first.data["id"]

        replay = self._post_order(key="order-1")
        self.assertEqual(replay.status_code, status.HTTP_200_OK, replay.content)
        self.assertEqual(replay.data["id"], order_id)
        self.assertEqual(Order.objects.count(), 1)

    def test_create_sku_not_found(self):
        response = self.client.post(
            "/api/v1/orders/",
            {"order_type": "rental", "sku": "does-not-exist", "term_periods": 1},
            format="json", HTTP_IDEMPOTENCY_KEY="order-x",
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_is_scoped_to_customer(self):
        self._post_order()
        other = User.objects.create_user(email="other@example.com", password=PASSWORD)
        other.status = UserStatus.ACTIVE
        other.kyc_tier = 1
        other.save()
        create_order(other, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1)

        listing = self.client.get("/api/v1/orders/")
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(listing.data["count"], 1)
        self.assertEqual(listing.data["results"][0]["order_type"], "rental")

    def test_detail_is_scoped_to_customer(self):
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        detail = self.client.get(f"/api/v1/orders/{order.pk}/")
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["total_amount"], "50")

    def test_rental_order_line_is_snapshot(self):
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        line = order.lines.get()
        self.assertEqual(line.description, "Rent Starter Miner x1 for 1 month(s)")
        self.assertEqual(line.amount, Decimal("50"))


class OrderPaymentTests(OrderFixtureMixin, APITestCase):
    def setUp(self):
        self._setUp_fixture(tier=1, fund="100")
        self.client.force_authenticate(user=self.user)

    def _pay(self, order):
        return self.client.post(
            f"/api/v1/orders/{order.pk}/pay/",
            {"method": "wallet_balance"},
            format="json",
        )

    def test_pay_with_balance_success(self):
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        before = self._balance()
        response = self._pay(order)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)

        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.PAID)
        self.assertIsNotNone(order.paid_at)
        allocation = MinerRigAllocation.objects.get(order=order)
        self.assertEqual(allocation.status, MinerRigAllocationStatus.RESERVED)
        self.assertEqual(self._balance(), before - Decimal("50"))
        self.assertEqual(self._revenue(), Decimal("50"))

        entry = JournalEntry.objects.get(reference_model="orders.Order", reference_id=order.pk)
        self.assertEqual(entry.status, EntryStatus.POSTED)
        self.assertEqual(entry.imbalance_by_asset(), {})

    def test_pay_insufficient_balance(self):
        account = ensure_user_account(self.user, self.asset)
        account.balance_cached = Decimal("1")
        account.save(update_fields=["balance_cached"])
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        response = self._pay(order)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["error"]["code"], "insufficient_balance")
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.AWAITING_PAYMENT)

    def test_pay_already_paid_returns_existing(self):
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        first = self._pay(order)
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        second = self._pay(order)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(OrderPayment.objects.filter(order=order).count(), 1)


class OrderCancelTests(OrderFixtureMixin, APITestCase):
    def setUp(self):
        self._setUp_fixture(tier=1, fund="100")
        self.client.force_authenticate(user=self.user)

    def test_cancel_unpaid_order(self):
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        response = self.client.post(f"/api/v1/orders/{order.pk}/cancel/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        allocation = MinerRigAllocation.objects.get(order=order)
        self.assertEqual(allocation.status, MinerRigAllocationStatus.RELEASED)
        self.assertEqual(self._balance(), Decimal("100"))

    def test_cancel_paid_order_refunds(self):
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        pay_order_with_balance(order, self.user)
        before = self._balance()
        response = self.client.post(
            f"/api/v1/orders/{order.pk}/cancel/", {"reason": "changed my mind"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.REFUNDED)
        allocation = MinerRigAllocation.objects.get(order=order)
        self.assertEqual(allocation.status, MinerRigAllocationStatus.RELEASED)
        self.assertEqual(self._balance(), before + Decimal("50"))
        self.assertIn("changed my mind", order.cancellation_reason)

    def test_cancel_terminal_order_conflicts(self):
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        Order.objects.filter(pk=order.pk).update(
            status=OrderStatus.FULFILLED,
            fulfilled_at=timezone.now(),
        )
        response = self.client.post(f"/api/v1/orders/{order.pk}/cancel/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)


class PromotionTests(OrderFixtureMixin, APITestCase):
    def setUp(self):
        self._setUp_fixture(tier=1)
        self.client.force_authenticate(user=self.user)

    def test_validate_promotion_returns_discount(self):
        Promotion.objects.create(
            code="SAVE5", name="Save 5", discount_type=DiscountType.PERCENTAGE,
            discount_value=Decimal("10"), is_active=True,
            status="active", max_redemptions_per_user=1,
        )
        response = self.client.post(
            "/api/v1/orders/promotions/validate/",
            {"code": "SAVE5", "order_type": "rental", "sku": self.sku.slug, "amount": "50"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.data["code"], "SAVE5")

    def test_validate_unknown_promotion(self):
        response = self.client.post(
            "/api/v1/orders/promotions/validate/",
            {"code": "NOPE", "order_type": "rental", "amount": "50"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["error"]["code"], "promotion_invalid")

    def test_promotion_list_is_public(self):
        self.client.force_authenticate(user=None)
        Promotion.objects.create(
            code="PUBLIC10", name="Public 10%", discount_type=DiscountType.PERCENTAGE,
            discount_value=Decimal("10"), is_active=True,
            status="active",
        )
        response = self.client.get("/api/v1/orders/promotions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)


class SkuModuleListTests(OrderFixtureMixin, APITestCase):
    def setUp(self):
        self._setUp_fixture(tier=1)

    def test_sku_list_is_public(self):
        self.client.force_authenticate(user=None)
        response = self.client.get("/api/v1/orders/skus/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["slug"], self.sku.slug)
        self.assertEqual(response.data[0]["rental_price"], "50")

    def test_module_list_is_public(self):
        self.client.force_authenticate(user=None)
        response = self.client.get("/api/v1/orders/modules/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["slug"], self.module.slug)


class OrderFulfillTests(OrderFixtureMixin, APITestCase):
    def setUp(self):
        self._setUp_fixture(tier=1)
        self.staff = User.objects.create_superuser(email="ops@example.com", password=PASSWORD)
        self.staff.mfa_enabled = True
        self.staff.save(update_fields=["mfa_enabled", "updated_at"])
        self.client.force_authenticate(user=self.user)

    def test_fulfill_requires_staff(self):
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        pay_order_with_balance(order, self.user)
        response = self.client.post(f"/api/v1/orders/{order.pk}/fulfill/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_fulfill_provisions_miner(self):
        self.client.force_authenticate(user=self.staff)
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=1, quantity=1,
        )
        pay_order_with_balance(order, self.user)
        response = self.client.post(f"/api/v1/orders/{order.pk}/fulfill/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.FULFILLED)
        self.assertIsNotNone(order.fulfilled_at)
        self.assertTrue(
            self.user.virtual_miners.filter(order=order, sku=self.sku).exists()
        )
        miner = self.user.virtual_miners.get(order=order)
        allocation = MinerRigAllocation.objects.get(order=order)
        self.assertEqual(allocation.status, MinerRigAllocationStatus.ACTIVE)
        self.assertEqual(allocation.miner_id, miner.pk)
        self.assertTrue(miner.allocated_rigs.filter(pk=self.rig.pk).exists())

    def test_fulfilment_rechecks_rig_health_before_activation(self):
        self.client.force_authenticate(user=self.staff)
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1,
        )
        pay_order_with_balance(order, self.user)
        self.rig.status = RigStatus.OFFLINE
        self.rig.save(update_fields=["status", "updated_at"])
        response = self.client.post(f"/api/v1/orders/{order.pk}/fulfill/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.content)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.PAID)
        self.assertFalse(self.user.virtual_miners.filter(order=order).exists())
        self.assertEqual(
            MinerRigAllocation.objects.get(order=order).status,
            MinerRigAllocationStatus.RESERVED,
        )

    def test_fulfill_rental_quantity_and_term_create_active_miners(self):
        self._fund(Decimal("200"))
        self.client.force_authenticate(user=self.staff)
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku,
            term_periods=2, quantity=2,
        )
        pay_order_with_balance(order, self.user)
        response = self.client.post(f"/api/v1/orders/{order.pk}/fulfill/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        miners = list(self.user.virtual_miners.filter(order=order))
        self.assertEqual(len(miners), 2)
        for miner in miners:
            self.assertEqual(miner.status, VirtualMinerStatus.ACTIVE)
            self.assertIsNotNone(miner.started_at)
            # Monthly billing x2 periods = ~60 days, not a hard-coded 30.
            remaining = miner.expires_at - timezone.now()
            self.assertGreater(remaining, datetime.timedelta(days=59))
            self.assertLess(remaining, datetime.timedelta(days=61))
        self.sku.refresh_from_db()
        self.assertEqual(self.sku.sold_count, 2)

    def test_expired_contract_releases_active_physical_capacity(self):
        self.client.force_authenticate(user=self.staff)
        order, _created = create_order(
            self.user, OrderType.RENTAL, sku=self.sku, term_periods=1, quantity=1,
        )
        pay_order_with_balance(order, self.user)
        response = self.client.post(f"/api/v1/orders/{order.pk}/fulfill/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        miner = self.user.virtual_miners.get(order=order)
        VirtualMiner.objects.filter(pk=miner.pk).update(
            expires_at=timezone.now() - datetime.timedelta(minutes=1)
        )
        result = expire_virtual_miners()
        self.assertEqual(result["expired"], 1)
        allocation = MinerRigAllocation.objects.get(order=order)
        self.assertEqual(allocation.status, MinerRigAllocationStatus.RELEASED)
        miner.refresh_from_db()
        self.assertEqual(miner.status, VirtualMinerStatus.EXPIRED)

    def test_fulfill_upgrade_installs_module_and_recomputes_effective(self):
        self.module.hashrate_bonus_ths = Decimal("10")
        self.module.power_draw_w_delta = Decimal("100")
        self.module.save(update_fields=["hashrate_bonus_ths", "power_draw_w_delta"])
        miner = VirtualMiner.objects.create(
            user=self.user,
            sku=self.sku,
            algorithm=self.sku.algorithm,
            reward_asset=self.sku.reward_asset,
            status=VirtualMinerStatus.PROVISIONING,
            base_hashrate_ths=Decimal("100"),
            effective_hashrate_ths=Decimal("100"),
            base_power_w=Decimal("500"),
            effective_power_w=Decimal("500"),
            effective_efficiency_jth=Decimal("5"),
            started_at=timezone.now(),
            expires_at=timezone.now() + datetime.timedelta(days=30),
        )
        self.client.force_authenticate(user=self.staff)
        order, _created = create_order(
            self.user, OrderType.UPGRADE, module=self.module, miner=miner, quantity=1,
        )
        pay_order_with_balance(order, self.user)
        response = self.client.post(f"/api/v1/orders/{order.pk}/fulfill/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self.assertTrue(
            VirtualMinerModule.objects.filter(miner=miner, module=self.module, order=order).exists()
        )
        miner.refresh_from_db()
        self.assertEqual(Decimal(miner.effective_hashrate_ths), Decimal("110"))
        self.assertEqual(Decimal(miner.effective_power_w), Decimal("600"))
        allocation = MinerRigAllocation.objects.get(order=order)
        self.assertEqual(allocation.status, MinerRigAllocationStatus.ACTIVE)
        self.assertEqual(allocation.miner_id, miner.pk)
        self.assertEqual(allocation.reserved_hashrate_ths, Decimal("10"))
