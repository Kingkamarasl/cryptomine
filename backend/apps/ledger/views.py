"""Read-only ledger endpoints: balances and statement history.

Nothing in this app moves money. Balances are derived from posted journal
lines, and the statement is an immutable append-only record - corrections are
posted as reversing entries, never edits.
"""
from drf_spectacular.utils import extend_schema
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.ledger.models import EntryLine, EntryStatus
from apps.ledger.serializers import BalanceSerializer, LedgerLineSerializer
from apps.ledger.services import user_balances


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
    def get(self, request):
        queryset = (
            EntryLine.objects.filter(
                account__owner_user=request.user,
                account__account_type__in=("asset", "liability"),
                entry__status=EntryStatus.POSTED,
            )
            .select_related("entry", "asset", "account")
            .order_by("-entry__posted_at", "-entry__created_at", "sequence")
        )

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request, view=self)
        if page is not None:
            serializer = LedgerLineSerializer(page, many=True, context={"request": request})
            return paginator.get_paginated_response(serializer.data)

        serializer = LedgerLineSerializer(queryset, many=True, context={"request": request})
        return Response(serializer.data)
