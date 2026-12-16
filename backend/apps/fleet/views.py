"""Public fleet-transparency endpoints and staff rig-control endpoints.

A self-operated fleet can prove its output; an unverifiable yield promise cannot.
The transparency reads are public and unauthenticated but report only recorded
rows. The rig-control endpoints (operating mode, fan control, fault injection)
are staff-only: they drive the simulated fleet physics that backs customer
virtual miners when no real rig API collector is present.
"""
import json
import logging
from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from .ingest import (
    SIGNATURE_HEADER,
    IngestError,
    extract_items,
    normalize_payout_item,
    normalize_telemetry_sample,
    record_pool_payout,
    record_telemetry,
    verify_signature,
)
from .models import (
    Facility,
    FleetCapacitySnapshot,
    MiningPool,
    MiningRig,
    PoolPayout,
    RigStatus,
    RigTelemetry,
)
from .serializers import (
    FleetStatusResponseSerializer,
    PoolPayoutListResponseSerializer,
    RigControlSerializer,
    RigTelemetryHistorySerializer,
)


# Imported lazily inside methods to avoid a circular import (miners -> fleet -> miners).
# This is acceptable here because the fault/injected event is only written on
# staff control actions, not on every request.
def _miner_event_models():
    from apps.miners.models import MinerEvent, MinerEventType
    return MinerEvent, MinerEventType

logger = logging.getLogger("apps.fleet.views")

ZERO = Decimal("0")
MAX_PAYOUTS = 100
MAX_TELEMETRY_POINTS = 288  # 24 hours at 30-second ticks = 2880; cap at 288 for UI

ZERO = Decimal("0")
MAX_PAYOUTS = 100


@extend_schema(tags=["fleet"])
class FleetStatusView(APIView):
    """GET /api/v1/fleet/status/ - facilities, rigs and latest capacity evidence."""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(summary="Fleet status", responses={200: FleetStatusResponseSerializer})
    def get(self, request):
        facilities = list(Facility.objects.order_by("code"))
        rigs = list(MiningRig.objects.select_related("facility").order_by("facility__code", "name"))

        seen: set[str] = set()
        snapshots: list[FleetCapacitySnapshot] = []
        for snapshot in FleetCapacitySnapshot.objects.order_by("algorithm", "-captured_at"):
            if snapshot.algorithm not in seen:
                seen.add(snapshot.algorithm)
                snapshots.append(snapshot)
        snapshots.sort(key=lambda item: item.algorithm)

        sellable = sum((item.sellable_ths for item in snapshots), ZERO)
        sold = sum((item.sold_ths for item in snapshots), ZERO)
        utilisation = (sold / sellable * 100).quantize(Decimal("0.001")) if sellable > 0 else ZERO

        capacity = {
            "data_source": "fleet_capacity_snapshot" if snapshots else "none",
            "total_measured_ths": sum((item.total_measured_ths for item in snapshots), ZERO),
            "sellable_ths": sellable,
            "sold_ths": sold,
            "unsold_ths": sum((item.unsold_ths for item in snapshots), ZERO),
            "utilisation_pct": utilisation,
            "over_capacity": any(item.over_capacity_ceiling for item in snapshots),
            "snapshots": snapshots,
        }
        payload = {
            "data_source": "fleet_database" if facilities or rigs else "none",
            "generated_at": timezone.now(),
            "telemetry_available": RigTelemetry.objects.exists(),
            "totals": {
                "facilities": len(facilities),
                "rigs": len(rigs),
                "rigs_online": sum(rig.status == RigStatus.ONLINE for rig in rigs),
                "measured_hashrate_ths": str(sum((rig.measured_hashrate_ths for rig in rigs), ZERO)),
            },
            "facilities": facilities,
            "rigs": rigs,
            "capacity": capacity,
        }
        return Response(FleetStatusResponseSerializer(payload).data)


@extend_schema(tags=["fleet"])
class PoolPayoutListView(APIView):
    """GET /api/v1/fleet/payouts/ - most recent verified pool receipts."""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        summary="Recent pool payouts",
        description="Newest pool receipts first. Optional ?limit= (1-100). Public.",
        responses={200: PoolPayoutListResponseSerializer},
    )
    def get(self, request):
        try:
            limit = int(request.query_params.get("limit", 50))
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, MAX_PAYOUTS))

        payouts = list(
            PoolPayout.objects.select_related("pool", "asset", "facility").order_by("-received_at")[:limit]
        )
        payload = {
            "data_source": "pool_payouts" if payouts else "none",
            "count": len(payouts),
            "results": payouts,
        }
        return Response(PoolPayoutListResponseSerializer(payload).data)


@extend_schema(tags=["fleet"])
class RigControlView(APIView):
    """Staff-only rig operating controls.

    GET    /api/v1/fleet/rigs/<pk>/controls/  - current operating state
    PATCH  /api/v1/fleet/rigs/<pk>/controls/  - update mode / fan / fault state
    """

    permission_classes = (IsAdminUser,)
    authentication_classes = ()

    @extend_schema(
        summary="Rig operating controls",
        responses={200: RigControlSerializer},
    )
    def get(self, request, pk):
        rig = self._get_rig(pk)
        serializer = RigControlSerializer(rig)
        return Response(serializer.data)

    @extend_schema(
        summary="Update rig operating controls",
        request=RigControlSerializer,
        responses={200: RigControlSerializer},
    )
    def patch(self, request, pk):
        rig = self._get_rig(pk)
        serializer = RigControlSerializer(rig, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            serializer.save()
            if "fault_state" in serializer.validated_data:
                rig.fault_injected_at = (
                    timezone.now() if rig.fault_state != "none" else None
                )
                rig.save(update_fields=["fault_injected_at", "updated_at"])
            MinerEvent, MinerEventType = _miner_event_models()
            changed = [
                field
                for field in (
                    "operating_mode",
                    "fan_mode",
                    "manual_fan_pct",
                    "temp_limit_c",
                )
                if field in serializer.validated_data
            ]
            if changed:
                # MinerEvent.miner is NOT NULL: mirror onto each allocated miner.
                MinerEvent.objects.bulk_create(
                    [
                        MinerEvent(
                            miner=miner,
                            event_type=MinerEventType.HASHRATE_CHANGED,
                            description=f"Rig {rig.name} controls updated: {', '.join(changed)}.",
                            data={
                                "rig_id": str(rig.pk),
                                "rig_name": rig.name,
                                "changed": changed,
                            },
                            visible_to_customer=False,
                        )
                        for miner in rig.allocated_miners.all()
                    ]
                )
        logger.warning("rig_controls_updated rig=%s fields=%s", rig.pk, changed)
        return Response(RigControlSerializer(rig).data)

    def _get_rig(self, pk):
        from django.shortcuts import get_object_or_404

        return get_object_or_404(MiningRig, pk=pk)


@extend_schema(tags=["fleet"])
class RigFaultView(APIView):
    """Staff-only fault injection and acknowledgement.

    POST /api/v1/fleet/rigs/<pk>/inject-fault/   - inject a simulated fault
    POST /api/v1/fleet/rigs/<pk>/clear-fault/    - acknowledge and clear a fault
    """

    permission_classes = (IsAdminUser,)
    authentication_classes = ()

    @extend_schema(
        summary="Inject simulated rig fault",
        request=None,
        responses={200: RigControlSerializer},
    )
    def post(self, request, pk, action):
        rig = self._get_rig(pk)
        if action == "inject-fault":
            fault_board = request.data.get("fault_board")
            fault_state = request.data.get("fault_state", "thermal")
            if fault_state not in ("thermal", "performance", "board"):
                return Response(
                    {"detail": "Invalid fault_state."}, status=status.HTTP_400_BAD_REQUEST
                )
            rig.fault_state = fault_state
            rig.fault_board = fault_board if fault_state == "board" else None
            rig.fault_injected_at = timezone.now()
            rig.fault_details = request.data.get("details", f"Injected {fault_state} fault.")
            rig.save(
                update_fields=[
                    "fault_state",
                    "fault_board",
                    "fault_injected_at",
                    "fault_details",
                    "updated_at",
                ]
            )
            logger.warning(
                "rig_fault_injected rig=%s state=%s board=%s",
                rig.pk, fault_state, fault_board,
            )
        elif action == "clear-fault":
            if rig.fault_state == "none":
                return Response(
                    {"detail": "No active fault to clear."}, status=status.HTTP_400_BAD_REQUEST
                )
            # Allow clearing only when cooled below restart threshold.
            sim_temp = (rig.sim_state or {}).get("board_temp_c", 0)
            if sim_temp >= rig.temp_limit_c - 10:
                return Response(
                    {
                        "detail": (
                            "Fault cannot be cleared: rig must cool below "
                            f"{rig.temp_limit_c - 10}°C first (currently {sim_temp:.1f}°C)."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            rig.fault_state = "none"
            rig.fault_board = None
            rig.fault_injected_at = None
            rig.fault_details = ""
            rig.save(
                update_fields=[
                    "fault_state",
                    "fault_board",
                    "fault_injected_at",
                    "fault_details",
                    "updated_at",
                ]
            )
            logger.warning("rig_fault_cleared rig=%s", rig.pk)
        else:
            return Response(
                {"detail": "Invalid action."}, status=status.HTTP_400_BAD_REQUEST
            )
        return Response(RigControlSerializer(rig).data)

    def _get_rig(self, pk):
        from django.shortcuts import get_object_or_404

        return get_object_or_404(MiningRig, pk=pk)


@extend_schema(tags=["fleet"])
class RigTelemetryHistoryView(APIView):
    """Staff-only rig telemetry history.

    GET /api/v1/fleet/rigs/<pk>/telemetry/  - latest telemetry samples
    """

    permission_classes = (IsAdminUser,)
    authentication_classes = ()

    @extend_schema(
        summary="Rig telemetry history",
        responses={200: RigTelemetryHistorySerializer},
    )
    def get(self, request, pk):
        rig = self._get_rig(pk)
        try:
            limit = int(request.query_params.get("limit", 60))
        except (TypeError, ValueError):
            limit = 60
        limit = max(1, min(limit, MAX_TELEMETRY_POINTS))

        samples = (
            RigTelemetry.objects.filter(rig=rig)
            .order_by("-recorded_at")[:limit]
        )
        # Return oldest-first so charts render left-to-right.
        samples = list(reversed(samples))
        serializer = RigTelemetryHistorySerializer(samples, many=True)
        return Response(
            {
                "rig_id": str(rig.pk),
                "rig_name": rig.name,
                "count": len(samples),
                "results": serializer.data,
                "latest": RigTelemetryHistorySerializer(samples[-1]).data if samples else None,
            }
        )

    def _get_rig(self, pk):
        return get_object_or_404(MiningRig, pk=pk)


def _parse_json_body(request):
    """Decode the raw body (needed for HMAC). Raises IngestError on bad JSON."""
    try:
        return json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError) as exc:
        raise IngestError(f"Invalid JSON body: {exc}") from exc


def _signature_error(request, secret: str, *, not_configured: str) -> Response | None:
    """Shared HMAC gate for signed push endpoints. None means authorized."""
    if not secret:
        return Response({"detail": not_configured}, status=status.HTTP_401_UNAUTHORIZED)
    signature = request.headers.get(SIGNATURE_HEADER, "")
    if not verify_signature(secret, request.body, signature):
        logger.warning("ingest_signature_invalid path=%s", request.path)
        return Response({"detail": "Invalid signature."}, status=status.HTTP_401_UNAUTHORIZED)
    return None


@extend_schema(tags=["fleet"])
class RigTelemetryIngestView(APIView):
    """Signed push endpoint for on-rig telemetry agents.

    POST /api/v1/fleet/rigs/<pk>/telemetry-ingest/
    Header: X-Signature: hex HMAC-SHA256(rig.telemetry_secret, raw body)
    Body: one telemetry sample object (flexible keys, see normalize_*).
    Writes a RigTelemetry row (source=rig_agent) and stamps the rig's
    collector status. Unauthenticated by design — the signature is the auth.
    """

    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        summary="Ingest rig telemetry (agent push, HMAC-signed)",
        request=None,
        responses={201: None},
    )
    def post(self, request, pk):
        rig = get_object_or_404(MiningRig, pk=pk)
        if (denied := _signature_error(
            request,
            rig.telemetry_secret,
            not_configured="Telemetry ingestion is not configured for this rig.",
        )) is not None:
            return denied
        try:
            payload = _parse_json_body(request)
            sample = normalize_telemetry_sample(payload if isinstance(payload, dict) else extract_items(payload)[0])
        except IngestError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        telemetry = record_telemetry(rig, sample, source="rig_agent")
        rig.last_collector_at = timezone.now()
        rig.last_collector_status = "ok"
        rig.last_collector_error = ""
        rig.save(update_fields=["last_collector_at", "last_collector_status", "last_collector_error", "updated_at"])
        return Response(
            {
                "id": str(telemetry.pk),
                "rig_id": str(rig.pk),
                "recorded_at": telemetry.recorded_at.isoformat(),
                "source": telemetry.source,
            },
            status=status.HTTP_201_CREATED,
        )


@extend_schema(tags=["fleet"])
class PoolPayoutWebhookView(APIView):
    """Signed payout webhook for pools / worker systems.

    POST /api/v1/fleet/pools/<pk>/payout-webhook/
    Header: X-Signature: hex HMAC-SHA256(pool.webhook_secret, raw body)
    Body: one payout object or a list. Recording is idempotent on tx_hash,
    so pool retries and redeliveries are safe. New rows are posted to the
    ledger by the accrual post_pool_payouts task.
    """

    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        summary="Ingest pool payout (signed webhook)",
        request=None,
        responses={201: None},
    )
    def post(self, request, pk):
        pool = get_object_or_404(MiningPool, pk=pk)
        if not pool.is_active:
            return Response({"detail": "Pool is inactive."}, status=status.HTTP_403_FORBIDDEN)
        if (denied := _signature_error(
            request,
            pool.webhook_secret,
            not_configured="Payout webhook is not configured for this pool.",
        )) is not None:
            return denied
        try:
            items = extract_items(_parse_json_body(request))
        except IngestError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        created = duplicates = errors = 0
        with transaction.atomic():
            for item in items:
                try:
                    kwargs = normalize_payout_item(item, pool)
                except IngestError as exc:
                    errors += 1
                    logger.warning("pool_webhook_item_skipped pool=%s error=%s", pool.pk, exc)
                    continue
                _row, was_created = record_pool_payout(pool, source="webhook", **kwargs)
                created += int(was_created)
                duplicates += int(not was_created)
        pool.last_ingest_at = timezone.now()
        pool.last_ingest_status = "ok" if not errors else "error"
        pool.last_ingest_error = f"{errors} payout item(s) failed to parse." if errors else ""
        pool.save(update_fields=["last_ingest_at", "last_ingest_status", "last_ingest_error", "updated_at"])
        return Response(
            {"created": created, "duplicates": duplicates, "errors": errors},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
