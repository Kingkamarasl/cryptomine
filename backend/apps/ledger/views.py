"""Read-only ledger endpoints: balances and statement history.

Nothing in this app moves money. Balances are derived from posted journal
lines, and the statement is an immutable append-only record - corrections are
posted as reversing entries, never edits.
"""
import csv
from datetime import UTC, datetime
from decimal import Decimal

from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.formatting import format_decimal
from apps.ledger.models import EntryLine, EntryStatus, NormalBalance
from apps.ledger.serializers import BalanceSerializer, LedgerLineSerializer
from apps.ledger.services import user_balances


def _statement_lines(request):
    """The customer's posted statement lines, oldest first, with optional
    date filters (``?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD``, inclusive of
    ``date_to`` days). Shared by the JSON statement and the CSV export."""
    queryset = EntryLine.objects.filter(
        account__owner_user=request.user,
        account__account_type__in=("asset", "liability"),
        entry__status=EntryStatus.POSTED,
    ).select_related("entry", "asset", "account")

    for param, lookup, upper in (("date_from", "entry__posted_at__gte", False), ("date_to", "entry__posted_at__lt", True)):
        raw = request.GET.get(param)
        if not raw:
            continue
        try:
            day = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError:
            continue
        if upper:
            day = day.replace(hour=23, minute=59, second=59, microsecond=999999)
        queryset = queryset.filter(**{lookup: day})

    return queryset.order_by("entry__posted_at", "entry__created_at", "sequence")


def _signed_amount(line) -> str:
    """Customer-facing delta: positive increases the balance. Mirrors
    LedgerLineSerializer.get_amount so CSV and JSON never disagree."""
    amount = line.amount
    if line.account.normal_balance == NormalBalance.CREDIT:
        amount = -amount
    return format_decimal(amount)


class SmallPagePagination(PageNumberPagination):
    """The ledger statement can be long; cap the page size modestly."""

    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


@extend_schema(tags=["ledger"])
class BalanceListView(APIView):
    """GET /api/v1/ledger/balances/

    One balance per asset the customer holds. Creates the underlying liability
    accounts on first access so a new user sees their accounts without a
    separate provisioning step.
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="My balances",
        description=(
            "Custodial balances derived from posted journal lines, one row per asset. "
            "Amounts are strings so 18-decimal crypto values round trip exactly."
        ),
        responses={200: BalanceSerializer(many=True)},
    )
    def get(self, request):
        accounts = user_balances(request.user)
        serializer = BalanceSerializer(accounts, many=True, context={"request": request})
        return Response(serializer.data)


@extend_schema(tags=["ledger"])
class StatementView(APIView):
    """GET /api/v1/ledger/statement/

    Paginated history of posted journal lines touching the customer's own
    accounts, newest first. Only `posted` entries appear: drafts and reversals
    are not part of the customer-visible record.
    """

    permission_classes = (IsAuthenticated,)
    pagination_class = SmallPagePagination

    @extend_schema(
        summary="My statement",
        description=(
            "Posted journal lines affecting the customer's accounts, newest first. "
            "A negative amount reduces the balance; a positive amount increases it."
        ),
        responses={200: LedgerLineSerializer(many=True)},
    )
    @extend_schema(
        parameters=[
            OpenApiParameter("date_from", str, description="Inclusive lower bound, YYYY-MM-DD."),
            OpenApiParameter("date_to", str, description="Inclusive upper bound (day), YYYY-MM-DD."),
        ]
    )
    def get(self, request):
        queryset = _statement_lines(request).order_by("-entry__posted_at", "-entry__created_at", "sequence")

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request, view=self)
        if page is not None:
            serializer = LedgerLineSerializer(page, many=True, context={"request": request})
            return paginator.get_paginated_response(serializer.data)

        serializer = LedgerLineSerializer(queryset, many=True, context={"request": request})
        return Response(serializer.data)


@extend_schema(tags=["ledger"])
class StatementCsvView(APIView):
    """GET /api/v1/ledger/statement.csv

    The same posted statement lines as the JSON endpoint, oldest first, with a
    running balance per (account, asset) computed from the full history so the
    opening rows are correct even when date filters clip the export. Amounts
    are customer-facing deltas: positive increases the balance.
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="Download statement (CSV)",
        parameters=[
            OpenApiParameter("date_from", str, description="Inclusive lower bound, YYYY-MM-DD."),
            OpenApiParameter("date_to", str, description="Inclusive upper bound (day), YYYY-MM-DD."),
        ],
    )
    def get(self, request):
        # Running balances need the whole history; date filters only clip which
        # rows are emitted, so a clipped export still shows correct balances.
        history = (
            EntryLine.objects.filter(
                account__owner_user=request.user,
                account__account_type__in=("asset", "liability"),
                entry__status=EntryStatus.POSTED,
            )
            .select_related("entry", "asset", "account")
            .order_by("entry__posted_at", "entry__created_at", "sequence")
        )

        window = _statement_lines(request).values_list("pk", flat=True)
        in_window = set(window) if (request.GET.get("date_from") or request.GET.get("date_to")) else None

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        stamp = request.GET.get("date_from") or ""
        until = request.GET.get("date_to") or ""
        name = f"cryptomine-statement_{stamp}_{until}".strip("_") or "cryptomine-statement"
        response["Content-Disposition"] = f'attachment; filename="{name}.csv"'

        writer = csv.writer(response)
        writer.writerow(
            ["posted_at_utc", "type", "description", "asset", "amount", "running_balance", "eur_value", "entry_id"]
        )

        running: dict[tuple, Decimal] = {}
        for line in history.iterator(chunk_size=500):
            delta = Decimal(_signed_amount(line))
            key = (line.account_id, line.asset_id)
            running[key] = running.get(key, Decimal(0)) + delta
            if in_window is not None and line.pk not in in_window:
                continue
            writer.writerow(
                [
                    line.entry.posted_at.strftime("%Y-%m-%d %H:%M:%S") if line.entry.posted_at else "",
                    line.entry.entry_type,
                    line.entry.description,
                    line.asset.symbol if line.asset else "",
                    format_decimal(delta),
                    format_decimal(running[key]),
                    line.entry.eur_value,
                    str(line.entry_id),
                ]
            )
        return response
