"""Public read-only catalogue and owner-scoped miner-detail endpoints.

Also serves per-miner telemetry history and simulation reports. Telemetry is
owned by the miner's customer (owner-scoped), mirroring the VirtualMiner
detail view's ownership model.
"""

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import generics
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.fleet.models import RigTelemetry
from apps.fleet.serializers import RigTelemetrySampleSerializer

from .models import HardwareModule, MinerSku, VirtualMiner
from .serializers import (
    HardwareModuleSerializer,
    MinerSkuSerializer,
    VirtualMinerDetailSerializer,
)


@extend_schema(tags=["miners"])
class MinerSkuListView(generics.ListAPIView):
    """GET /api/v1/miners/skus/ - active rentable SKUs, public."""

    serializer_class = MinerSkuSerializer
    permission_classes = (AllowAny,)
    authentication_classes = ()
    pagination_class = None

    @extend_schema(summary="Rentable miner SKUs", responses={200: MinerSkuSerializer(many=True)})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return MinerSku.objects.filter(is_active=True).select_related("reward_asset", "rental_asset").order_by(
            "sort_order", "rental_price"
        )


@extend_schema(tags=["miners"])
class HardwareModuleListView(generics.ListAPIView):
    """GET /api/v1/miners/modules/ - upgrade modules on sale, public."""

    serializer_class = HardwareModuleSerializer
    permission_classes = (AllowAny,)
    authentication_classes = ()
    pagination_class = None

    @extend_schema(summary="Upgrade modules", responses={200: HardwareModuleSerializer(many=True)})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return HardwareModule.objects.filter(status="active").select_related("price_asset").order_by(
            "module_type", "sort_order", "price"
        )


@extend_schema(tags=["miners"])
class VirtualMinerListView(generics.ListAPIView):
    """GET /api/v1/miners/mine/ - the current customer's provisioned contracts."""

    serializer_class = VirtualMinerDetailSerializer
    permission_classes = (IsAuthenticated,)
    pagination_class = None
    queryset = VirtualMiner.objects.none()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return VirtualMiner.objects.none()
        return (
            VirtualMiner.objects.filter(user=self.request.user)
            .select_related("sku", "reward_asset")
            .order_by("-created_at")
        )


@extend_schema(tags=["miners"])
class VirtualMinerDetailView(generics.RetrieveAPIView):
    """GET /api/v1/miners/<pk>/ - contracted hashrate and term, owner only.

    The payload carries per-customer financials (lifetime net reward, label,
    status, expiry), so despite the unguessable UUID it is not a public
    capability URL: customers see only their own miners (404 otherwise) and
    staff use the backoffice surface.
    """

    serializer_class = VirtualMinerDetailSerializer
    permission_classes = (IsAuthenticated,)
    lookup_url_kwarg = "pk"

    @extend_schema(summary="Miner detail", responses={200: VirtualMinerDetailSerializer})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return VirtualMiner.objects.none()
        queryset = VirtualMiner.objects.select_related("sku", "reward_asset")
        if self.request.user.is_staff or self.request.user.is_superuser:
            return queryset
        return queryset.filter(user=self.request.user)


@extend_schema(tags=["miners"])
class VirtualMinerTelemetryView(APIView):
    """Owner-scoped miner telemetry history.

    GET /api/v1/miners/<pk>/telemetry/  - latest telemetry samples
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="Miner telemetry history",
        responses={200: None},
    )
    def get(self, request, pk):
        miner = self._get_miner(pk)
        try:
            limit = int(request.query_params.get("limit", 60))
        except (TypeError, ValueError):
            limit = 60
        limit = max(1, min(limit, 288))

        rigs = miner.allocated_rigs.all()
        samples = RigTelemetry.objects.none()
        if rigs.exists():
            samples = RigTelemetry.objects.filter(rig__in=rigs).order_by("-recorded_at")[:limit]
        samples = list(reversed(samples))

        return Response(
            {
                "miner_id": str(miner.pk),
                "miner_name": miner.name,
                "count": len(samples),
                "results": RigTelemetrySampleSerializer(samples, many=True).data,
                "latest": (
                    RigTelemetrySampleSerializer(samples[-1]).data if samples else None
                ),
            }
        )

    def _get_miner(self, pk):
        from django.shortcuts import get_object_or_404

        queryset = VirtualMiner.objects.all()
        if not self.request.user.is_staff:
            queryset = queryset.filter(user=self.request.user)
        return get_object_or_404(queryset, pk=pk)


@extend_schema(tags=["miners"])
class VirtualMinerReportView(APIView):
    """Owner-scoped simulation report export.

    GET /api/v1/miners/<pk>/report/  - JSON report of rig state, config,
    performance and events (mirrors the Antminer simulator's export).
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="Export miner simulation report",
        responses={200: None},
    )
    def get(self, request, pk):
        miner = self._get_miner(pk)
        rigs = miner.allocated_rigs.all()
        rig = rigs.first()
        sim_state = rig.sim_state if rig else {}

        report = {
            "generated_at": timezone.now().isoformat(),
            "notice": "All values are locally simulated; no real mining or pool connection.",
            "miner": {
                "id": str(miner.pk),
                "name": miner.name,
                "sku": miner.sku.name,
                "algorithm": miner.algorithm,
                "status": miner.status,
                "effective_hashrate_ths": str(miner.effective_hashrate_ths),
                "effective_power_w": str(miner.effective_power_w),
                "uptime_pct": str(miner.uptime_pct),
                "expires_at": miner.expires_at.isoformat() if miner.expires_at else None,
                "is_sandbox": miner.is_sandbox,
            },
            "rig": {
                "id": str(rig.pk) if rig else None,
                "name": rig.name if rig else None,
                "model": rig.model if rig else None,
                "operating_mode": rig.operating_mode if rig else None,
                "fan_mode": rig.fan_mode if rig else None,
                "temp_limit_c": rig.temp_limit_c if rig else None,
                "fault_state": rig.fault_state if rig else "none",
                "fault_board": rig.fault_board if rig else None,
                "nominal_hashrate_ths": str(rig.nominal_hashrate_ths) if rig else None,
                "power_draw_w": str(rig.power_draw_w) if rig else None,
            } if rig else None,
            "sim_state": sim_state,
            "latest_telemetry": (
                RigTelemetrySampleSerializer(
                    RigTelemetry.objects.filter(rig__in=rigs).order_by("-recorded_at").first()
                ).data
                if rigs.exists()
                else None
            ),
        }
        return Response(report)

    def _get_miner(self, pk):
        from django.shortcuts import get_object_or_404

        queryset = VirtualMiner.objects.all()
        if not self.request.user.is_staff:
            queryset = queryset.filter(user=self.request.user)
        return get_object_or_404(queryset, pk=pk)
