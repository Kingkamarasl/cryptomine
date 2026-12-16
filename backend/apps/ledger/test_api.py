"""API tests for the read-only ledger surface (balances and statement).

The ledger is the source of truth for every balance on the platform, so these
tests assert that the endpoints expose exactly what is posted - nothing more,
nothing less - and that a customer can never see another customer's lines.
"""
from decimal import Decimal

from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.ledger.codes import user_account_code
from apps.ledger.models import (
    Account,
    AccountType,
    EntryType,
    JournalEntry,
)
from apps.ledger.services import ensure_user_accounts
from apps.pricing.models import Asset, AssetStatus

PASSWORD = "test-password-123"


def _make_client_user(email: str = "renter@example.com") -> User:
    return User.objects.create_user(email=email, password=PASSWORD)


def _make_asset(slug: str = "litecoin-ltc") -> Asset:
    """A second enabled asset so balances are per-asset, not just BTC."""
    return Asset.objects.create(
        slug=slug,
        symbol="LTC",
        chain="btc",
        name="Litecoin",
        decimals=8,
        status=AssetStatus.ENABLED,
    )


def _post_entry(user: User, asset: Asset, amount: Decimal, entry_type=EntryType.DEPOSIT, key: str = "test"):
    """Credit the customer's liability account and debit treasury."""
    ensure_user_accounts(user)
    liability = Account.objects.get(code=user_account_code(user.id, asset.slug))
    treasury = Account.objects.get(code=f"platform:treasury:{asset.slug}")
    entry = JournalEntry.objects.create(
        entry_type=entry_type,
        idempotency_key=key,
        description="test credit",
    )
    from apps.ledger.models import EntryLine

    EntryLine.objects.create(
        entry=entry, account=treasury, asset=asset, amount=amount, sequence=0
    )
    EntryLine.objects.create(
        entry=entry, account=liability, asset=asset, amount=-amount, sequence=1
    )
    entry.post()
    return entry


class BalanceTests(APITestCase):
    url = "/api/v1/ledger/balances/"

    def setUp(self):
        self.user = _make_client_user()
        self.btc = Asset.objects.get(slug="bitcoin-btc")
        self.eth = _make_asset()
        self.client.force_authenticate(user=self.user)

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_balances_created_lazily_and_returned_per_asset(self):
        """No accounts exist yet; the endpoint materialises them per enabled asset."""
        self.assertEqual(Account.objects.filter(owner_user=self.user).count(), 0)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        symbols = {row["asset"]["symbol"] for row in response.data}
        self.assertIn("BTC", symbols)
        # USDT exists on two chains (evm, tron) so distinct symbols < account rows.
        self.assertEqual(
            Account.objects.filter(owner_user=self.user, account_type=AccountType.LIABILITY).count(),
            len(response.data),
        )
        # Every balance starts at zero.
        for row in response.data:
            self.assertEqual(row["available"], "0")
            self.assertEqual(row["pending"], "0")
            self.assertEqual(row["eur_value"], "0")

    def test_available_matches_posted_lines(self):
        _post_entry(self.user, self.btc, Decimal("0.25"), key="bal-btc-1")
        response = self.client.get(self.url)
        btc = next(row for row in response.data if row["asset"]["symbol"] == "BTC")
        self.assertEqual(btc["available"], "0.25")

    def test_customer_only_sees_own_accounts(self):
        other = _make_client_user("other@example.com")
        _post_entry(self.user, self.btc, Decimal("1"), key="bal-owner")
        _post_entry(other, self.btc, Decimal("9"), key="bal-other")
        response = self.client.get(self.url)
        amounts = {row["asset"]["symbol"]: row["available"] for row in response.data}
        self.assertEqual(amounts["BTC"], "1")


class StatementTests(APITestCase):
    url = "/api/v1/ledger/statement/"

    def setUp(self):
        self.user = _make_client_user()
        self.btc = Asset.objects.get(slug="bitcoin-btc")
        self.client.force_authenticate(user=self.user)

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_statement_lists_posted_lines_newest_first(self):
        _post_entry(self.user, self.btc, Decimal("0.1"), key="stmt-1")
        _post_entry(self.user, self.btc, Decimal("0.2"), key="stmt-2")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.data["count"], 2)
        amounts = [row["amount"] for row in response.data["results"]]
        # Newest first: 0.2 then 0.1.
        self.assertEqual(amounts, ["0.2", "0.1"])

    def test_statement_excludes_draft_entries(self):
        ensure_user_accounts(self.user)
        liability = Account.objects.get(code=user_account_code(self.user.id, self.btc.slug))
        treasury = Account.objects.get(code=f"platform:treasury:{self.btc.slug}")
        entry = JournalEntry.objects.create(
            entry_type=EntryType.DEPOSIT,
            idempotency_key="stmt-draft",
            description="never posted",
        )
        from apps.ledger.models import EntryLine

        EntryLine.objects.create(
            entry=entry, account=treasury, asset=self.btc, amount=Decimal("5"), sequence=0
        )
        EntryLine.objects.create(
            entry=entry, account=liability, asset=self.btc, amount=Decimal("-5"), sequence=1
        )
        # Deliberately not posted.

        response = self.client.get(self.url)
        self.assertEqual(response.data["count"], 0)

    def test_customer_only_sees_own_lines(self):
        other = _make_client_user("other@example.com")
        _post_entry(self.user, self.btc, Decimal("1"), key="stmt-owner")
        _post_entry(other, self.btc, Decimal("9"), key="stmt-other")
        response = self.client.get(self.url)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["amount"], "1")

    def test_line_shape(self):
        _post_entry(self.user, self.btc, Decimal("0.5"), key="stmt-shape")
        response = self.client.get(self.url)
        row = response.data["results"][0]
        for field in (
            "id",
            "entry_type",
            "description",
            "asset",
            "amount",
            "eur_value",
            "posted_at",
            "status",
        ):
            self.assertIn(field, row)
        self.assertEqual(row["entry_type"], "deposit")
        self.assertEqual(row["status"], "posted")
        self.assertEqual(row["asset"]["symbol"], "BTC")


class StatementCsvTests(APITestCase):
    """The downloadable statement must agree with the JSON ledger: same rows,
    customer-facing signed deltas, and a running balance that is correct even
    when date filters clip which rows are emitted."""

    url = "/api/v1/ledger/statement.csv"

    def setUp(self):
        self.user = _make_client_user()
        self.btc = Asset.objects.get(slug="bitcoin-btc")
        self.client.force_authenticate(user=self.user)

    def _rows(self, response):
        import csv
        from io import StringIO

        return list(csv.reader(StringIO(response.content.decode("utf-8"))))

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_headers_and_signed_amounts(self):
        _post_entry(self.user, self.btc, Decimal("0.25"), key="csv-1")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn("attachment", response["Content-Disposition"])
        rows = self._rows(response)
        self.assertEqual(
            rows[0],
            ["posted_at_utc", "type", "description", "asset", "amount", "running_balance", "eur_value", "entry_id"],
        )
        # A deposit credits the customer's liability account: positive delta.
        self.assertEqual(rows[1][3], "BTC")
        self.assertEqual(rows[1][4], "0.25")
        self.assertEqual(rows[1][5], "0.25")

    def test_running_balance_accumulates_oldest_first(self):
        _post_entry(self.user, self.btc, Decimal("0.1"), key="csv-a")
        _post_entry(self.user, self.btc, Decimal("0.2"), key="csv-b")
        rows = self._rows(self.client.get(self.url))[1:]
        self.assertEqual([r[4] for r in rows], ["0.1", "0.2"])
        self.assertEqual([r[5] for r in rows], ["0.1", "0.3"])

    def test_date_filter_clips_rows_but_keeps_running_balance_correct(self):
        from datetime import timedelta

        from django.utils import timezone as dj_timezone

        first = _post_entry(self.user, self.btc, Decimal("0.4"), key="csv-old")
        second = _post_entry(self.user, self.btc, Decimal("0.6"), key="csv-new")
        # Post the first entry well in the past so the window excludes it.
        JournalEntry.objects.filter(pk=first.pk).update(posted_at=dj_timezone.now() - timedelta(days=10))
        window_start = (second.posted_at or dj_timezone.now()).date().isoformat()
        rows = self._rows(self.client.get(self.url, {"date_from": window_start}))[1:]
        # Only the newest entry falls inside the window...
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][4], "0.6")
        # ...but its running balance still includes the clipped history.
        self.assertEqual(Decimal(rows[0][5]), Decimal("1.0"))

    def test_customer_only_sees_own_lines(self):
        other = _make_client_user("other-csv@example.com")
        _post_entry(self.user, self.btc, Decimal("1"), key="csv-owner")
        _post_entry(other, self.btc, Decimal("9"), key="csv-other")
        rows = self._rows(self.client.get(self.url))[1:]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][4], "1")
