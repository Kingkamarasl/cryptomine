"""Public accrual transparency and authenticated earnings reads.

No endpoint in this module mutates a financial record. Epochs are opened,
closed and settled by `apps.accrual.tasks`; this surface only reads them.
"""

from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import AccrualEpoch, EarningsDailySummary, RewardProjection, ShortfallEvent, UserAccrual
from .serializers import (
    AccrualEpochSerializer,
    EarningsDailySummarySerializer,
    RewardProjectionSerializer,
    ShortfallEventSerializer,
    UserAccrualSerializer,
)


def _limit(request, default=50, maximum=200) -> int:
    try:
        value = int(request.query_params.get("limit", default))
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, maximum))


@extend_schema(tags=["accrual"])
class EpochListView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = ()

    @extend_schema(summary="Epoch transparency", responses={200: AccrualEpochSerializer(many=True)})
    def get(self, request):
        queryset = (
            AccrualEpoch.objects.select_related("reward_asset")
            .prefetch_related("reward_pools__asset")
            .order_by("-period_end", "algorithm")
        )
        status_filter = request.query_params.get("status")
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        algorithm_filter = request.query_params.get("algorithm")
        if algorithm_filter:
            queryset = queryset.filter(algorithm=algorithm_filter)
        epochs = list(queryset[: _limit(request)])
        return Response(
            {
                "results": AccrualEpochSerializer(epochs, many=True).data,
                "count": len(epochs),
                "data_source": "accrual_epochs" if epochs else "none",
            }
        )


@extend_schema(tags=["accrual"])
class EpochDetailView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = ()

    @extend_schema(summary="Epoch detail", responses={200: AccrualEpochSerializer})
    def get(self, request, pk):
        epoch = (
            AccrualEpoch.objects.select_related("reward_asset")
            .prefetch_related("reward_pools__asset")
            .filter(pk=pk)
            .first()
        )
        if epoch is None:
            return Response({"error": {"code": "not_found", "message": "Epoch not found.", "details": {}}}, status=404)
        return Response(AccrualEpochSerializer(epoch).data)


@extend_schema(tags=["accrual"])
class EpochAccrualsView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = ()

    @extend_schema(summary="Epoch arithmetic", responses={200: UserAccrualSerializer(many=True)})
    def get(self, request, pk):
        if not AccrualEpoch.objects.filter(pk=pk).exists():
            return Response({"error": {"code": "not_found", "message": "Epoch not found.", "details": {}}}, status=404)
        accruals = list(
            UserAccrual.objects.filter(epoch_id=pk)
            .select_related("asset", "epoch")
            .order_by("-hashrate_share", "-net_amount")[: _limit(request)]
        )
        # Public per-epoch evidence must not identify which customer earned what.
        return Response(
            {
                "results": UserAccrualSerializer(accruals, many=True).data,
                "count": len(accruals),
                "customer_identity_redacted": True,
            }
        )


@extend_schema(tags=["accrual"])
class EarningsView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = ()

    @extend_schema(summary="My realised earnings", responses={200: EarningsDailySummarySerializer(many=True)})
    def get(self, request):
        queryset = EarningsDailySummary.objects.filter(user=request.user).select_related("asset").order_by("-day", "asset__slug")
        rows = list(queryset[: _limit(request, default=365, maximum=3650)])
        return Response(
            {
                "results": EarningsDailySummarySerializer(rows, many=True).data,
                "count": len(rows),
                "data_source": "earnings_daily_summary" if rows else "none",
            }
        )


@extend_schema(tags=["accrual"])
class ProjectionListView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = ()

    @extend_schema(summary="Labelled earnings projections", responses={200: RewardProjectionSerializer(many=True)})
    def get(self, request):
        queryset = RewardProjection.objects.select_related("sku", "asset", "based_on_epoch").order_by("-computed_at")
        sku_ref = request.query_params.get("sku")
        if sku_ref:
            queryset = queryset.filter(sku_id=sku_ref) if _looks_like_uuid(sku_ref) else queryset.filter(sku__slug=sku_ref)
        projections = list(queryset[: _limit(request)])
        return Response(
            {
                "results": RewardProjectionSerializer(projections, many=True).data,
                "count": len(projections),
                "data_source": "reward_projections" if projections else "none",
            }
        )


def _looks_like_uuid(value: str) -> bool:
    try:
        import uuid

        uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return False
    return True


@extend_schema(tags=["accrual"])
class ShortfallListView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = ()

    @extend_schema(summary="Recorded shortfalls", responses={200: ShortfallEventSerializer(many=True)})
    def get(self, request):
        queryset = ShortfallEvent.objects.select_related("epoch", "asset").order_by("-detected_at")
        if request.query_params.get("open") in {"1", "true", "yes"}:
            queryset = queryset.filter(resolution="open")
        shortfalls = list(queryset[: _limit(request)])
        return Response(
            {
                "results": ShortfallEventSerializer(shortfalls, many=True).data,
                "count": len(shortfalls),
                "data_source": "shortfall_events" if shortfalls else "none",
            }
        )

