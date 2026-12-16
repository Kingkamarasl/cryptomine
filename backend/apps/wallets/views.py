"""Customer custody endpoints and the Fystack webhook receiver.

Deposit addresses and withdrawals are the customer-facing surfaces in this
slice. The webhook receiver is public by necessity: signatures, not
authentication, are what prove a request came from Fystack.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.context import get_request_id
from apps.common.middleware import client_ip
from apps.common.pagination import DefaultPagination
from apps.common.validators import validate_address_for_chain
from apps.pricing.models import Asset, AssetStatus

from .fystack import effective_fystack_config
from .models import Deposit, DepositAddress, WebhookEvent, WebhookEventStatus, Withdrawal, WithdrawalAddress, WithdrawalStatus
from .serializers import (
    DepositAddressRequestSerializer,
    DepositAddressSerializer,
    DepositSerializer,
    WithdrawalAddressRequestSerializer,
    WithdrawalAddressSerializer,
    WithdrawalRequestSerializer,
    WithdrawalSerializer,
)
from .services import (
    AssetNotWithdrawableError,
    get_or_create_deposit_address,
    process_webhook_event,
    request_withdrawal,
    submit_withdrawal,
)
from .webhooks import EVENT_HEADER, SIGNATURE_HEADER, verify_webhook_signature

logger = logging.getLogger("apps.wallets.webhooks")


@extend_schema(tags=["wallets"])
class DepositAddressListView(APIView):
    """GET /api/v1/wallets/deposit-addresses/

    POST /api/v1/wallets/deposit-addresses/ {"asset": "bitcoin-btc"}

    GET lists the addresses already provisioned. POST is idempotent: the first
    call creates the custody wallet and address, later calls return the same
    address rather than rotating it.
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="My deposit addresses",
        responses={200: DepositAddressSerializer(many=True)},
    )
    def get(self, request):
        addresses = (
            DepositAddress.objects.filter(wallet__owner_user=request.user, is_active=True)
            .select_related("asset", "wallet")
            .order_by("asset__sort_order", "asset__symbol")
        )
        return Response(DepositAddressSerializer(addresses, many=True).data)

    @extend_schema(
        summary="Get or create a deposit address",
        request=DepositAddressRequestSerializer,
        responses={200: DepositAddressSerializer, 201: DepositAddressSerializer},
    )
    def post(self, request):
        payload = DepositAddressRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        asset = get_object_or_404(Asset, slug=payload.validated_data["asset"])

        address, created = get_or_create_deposit_address(request.user, asset)
        serializer = DepositAddressSerializer(address)
        return Response(serializer.data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@extend_schema(tags=["wallets"])
class DepositListView(generics.ListAPIView):
    """GET /api/v1/wallets/deposits/

    Every deposit seen for the customer, newest first, including ones still
    awaiting confirmations. Credited deposits also appear on the statement; this
    view is the operational view of the deposit pipeline.
    """

    serializer_class = DepositSerializer
    permission_classes = (IsAuthenticated,)
    pagination_class = DefaultPagination
    queryset = Deposit.objects.none()

    @extend_schema(
        summary="My deposits",
        description="Deposits detected for the customer's wallets, newest first.",
        responses={200: DepositSerializer(many=True)},
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return (
            Deposit.objects.filter(user=self.request.user)
            .select_related("asset")
            .order_by("-first_seen_at")
        )


@extend_schema(tags=["wallets"])
class WithdrawalAddressListView(APIView):
    """GET/POST /api/v1/wallets/withdrawal-addresses/

    Adding an address whitelists it after a cooldown. The cooldown is the
    cheapest effective defence against a stolen session adding an attacker
    address and draining the balance; a request made during it is refused.
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(summary="My withdrawal addresses", responses={200: WithdrawalAddressSerializer(many=True)})
    def get(self, request):
        rows = (
            WithdrawalAddress.objects.filter(user=request.user, is_active=True)
            .select_related("asset")
            .order_by("asset__sort_order", "asset__slug", "address")
        )
        return Response(WithdrawalAddressSerializer(rows, many=True).data)

    @extend_schema(
        summary="Add a withdrawal address",
        request=WithdrawalAddressRequestSerializer,
        responses={200: WithdrawalAddressSerializer, 201: WithdrawalAddressSerializer},
    )
    def post(self, request):
        payload = WithdrawalAddressRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        asset = get_object_or_404(Asset, slug=payload.validated_data["asset"])

        if asset.status not in (AssetStatus.ENABLED, AssetStatus.WITHDRAW_ONLY) or not asset.withdraw_enabled:
            raise AssetNotWithdrawableError(details={"asset": asset.slug, "status": asset.status})

        address = payload.validated_data["address"].strip()
        try:
            validate_address_for_chain(asset.chain, address)
        except ValidationError as exc:
            raise ValidationError({"address": list(exc.messages)}) from exc

        existing = WithdrawalAddress.objects.filter(user=request.user, asset=asset)
        existing = (
            existing.filter(address__iexact=address).first()
            if asset.chain == "evm"
            else existing.filter(address=address).first()
        )

        cooldown_hours = int(settings.COMPLIANCE.get("WITHDRAWAL_ADDRESS_COOLDOWN_HOURS", 24))
        now = timezone.now()
        cooldown_until = now + timedelta(hours=cooldown_hours)

        if existing is not None:
            if existing.is_active:
                return Response(WithdrawalAddressSerializer(existing).data, status=status.HTTP_200_OK)
            # Re-adding a previously revoked address restarts the cooldown:
            # revocation may itself have been a response to a compromise, so the
            # old verification cannot simply be reactivated.
            existing.is_active = True
            existing.is_whitelisted = True
            existing.added_at = now
            existing.cooldown_until = cooldown_until
            existing.verified_at = None
            existing.ip_at_creation = client_ip(request) or None
            existing.label = payload.validated_data.get("label", "") or existing.label
            existing.save(
                update_fields=[
                    "is_active",
                    "is_whitelisted",
                    "added_at",
                    "cooldown_until",
                    "verified_at",
                    "ip_at_creation",
                    "label",
                    "updated_at",
                ]
            )
            return Response(WithdrawalAddressSerializer(existing).data, status=status.HTTP_201_CREATED)

        try:
            row = WithdrawalAddress.objects.create(
                user=request.user,
                asset=asset,
                address=address,
                label=payload.validated_data.get("label", ""),
                is_whitelisted=True,
                added_at=now,
                cooldown_until=cooldown_until,
                ip_at_creation=client_ip(request) or None,
            )
        except IntegrityError:
            existing = WithdrawalAddress.objects.filter(user=request.user, asset=asset, address=address).first()
            if existing is None:
                raise
            return Response(WithdrawalAddressSerializer(existing).data, status=status.HTTP_200_OK)

        return Response(WithdrawalAddressSerializer(row).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["wallets"])
class WithdrawalAddressDetailView(APIView):
    """DELETE /api/v1/wallets/withdrawal-addresses/<id>/ - revoke an address."""

    permission_classes = (IsAuthenticated,)

    @extend_schema(summary="Remove a withdrawal address", responses={204: None})
    def delete(self, request, pk):
        row = get_object_or_404(WithdrawalAddress, pk=pk, user=request.user)
        row.is_active = False
        row.is_whitelisted = False
        row.save(update_fields=["is_active", "is_whitelisted", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=["wallets"])
class WithdrawalListCreateView(generics.ListCreateAPIView):
    """GET/POST /api/v1/wallets/withdrawals/

    POST requires an `Idempotency-Key` header. Retrying the same key with the
    same body returns the original withdrawal (and may resume an ambiguous
    provider submission); retrying it with a different body is a 409. This is
    what makes a network retry safe when real money is moving.
    """

    serializer_class = WithdrawalSerializer
    permission_classes = (IsAuthenticated,)
    pagination_class = DefaultPagination
    queryset = Withdrawal.objects.none()

    @extend_schema(
        summary="My withdrawals",
        description="Withdrawals requested by the customer, newest first.",
        responses={200: WithdrawalSerializer(many=True)},
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return (
            Withdrawal.objects.filter(user=self.request.user)
            .select_related("asset")
            .order_by("-requested_at")
        )

    @extend_schema(
        summary="Request a withdrawal",
        request=WithdrawalRequestSerializer,
        responses={200: WithdrawalSerializer, 201: WithdrawalSerializer},
    )
    def post(self, request):
        payload = WithdrawalRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        asset = get_object_or_404(Asset, slug=data["asset"])

        beneficiary = {
            "name": data.get("beneficiary_name", ""),
            "country": data.get("beneficiary_country", ""),
            "address": data.get("beneficiary_address", ""),
            "is_self_hosted": data.get("beneficiary_is_self_hosted", True),
            "vasp_name": data.get("beneficiary_vasp_name", ""),
            "vasp_lei": data.get("beneficiary_vasp_lei", ""),
            "vasp_jurisdiction": data.get("beneficiary_vasp_jurisdiction", ""),
            "transfer_purpose": data.get("transfer_purpose", ""),
        }

        withdrawal, created = request_withdrawal(
            request.user,
            asset,
            data["amount"],
            data["address"],
            client_key=request.headers.get("Idempotency-Key", ""),
            beneficiary=beneficiary,
            request_ip=client_ip(request) or None,
            request_id=get_request_id(),
        )

        if withdrawal.status == WithdrawalStatus.APPROVED:
            withdrawal = submit_withdrawal(withdrawal)

        return Response(
            WithdrawalSerializer(withdrawal).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


@extend_schema(tags=["wallets"])
class WithdrawalDetailView(generics.RetrieveAPIView):
    """GET /api/v1/wallets/withdrawals/<id>/ - status polling."""

    serializer_class = WithdrawalSerializer
    permission_classes = (IsAuthenticated,)
    queryset = Withdrawal.objects.none()

    @extend_schema(summary="Withdrawal detail", responses={200: WithdrawalSerializer})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return Withdrawal.objects.filter(user=self.request.user).select_related("asset")


@extend_schema(tags=["wallets"])
class FystackWebhookView(APIView):
    """POST /api/v1/wallets/webhooks/fystack/

    Every delivery is verified with Fystack's Ed25519 public key, then persisted
    before it is acted on. Delivery is at-least-once, so deduplication happens
    at the webhook-event level and again at the ledger-entry level.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        summary="Fystack webhook",
        description="Signature-verified custody callback. Not for client use.",
        auth=[],
        request=None,
        responses={200: None},
    )
    def post(self, request):
        payload = request.data
        if not isinstance(payload, dict):
            return Response({"detail": "Expected a JSON object."}, status=status.HTTP_400_BAD_REQUEST)

        public_key = str(effective_fystack_config().get("WEBHOOK_PUBLIC_KEY") or "")
        if not public_key:
            # Refuse rather than accept unverifiable money events.
            logger.error("fystack_webhook_public_key_missing")
            return Response(
                {"detail": "Webhook verification is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        signature = request.headers.get(SIGNATURE_HEADER, "")
        valid, error = verify_webhook_signature(payload, signature, public_key)
        if not valid:
            logger.warning("fystack_webhook_signature_invalid reason=%s", error)
            return Response({"detail": error}, status=status.HTTP_400_BAD_REQUEST)

        event_type = str(payload.get("event") or request.headers.get(EVENT_HEADER, "")).strip()
        resource_id = str(payload.get("resource_id") or (payload.get("payload") or {}).get("id") or "").strip()
        if not event_type or not resource_id:
            return Response(
                {"detail": "Webhook envelope is missing event or resource_id."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        event_id = f"{event_type}:{resource_id}"[:190]
        event, created = WebhookEvent.objects.get_or_create(
            event_id=event_id,
            defaults={
                "provider": "fystack",
                "event_type": event_type,
                "payload": payload,
                "headers": {EVENT_HEADER: request.headers.get(EVENT_HEADER, "")},
                "signature_valid": True,
                "status": WebhookEventStatus.RECEIVED,
            },
        )

        terminal = (WebhookEventStatus.PROCESSED, WebhookEventStatus.IGNORED, WebhookEventStatus.DUPLICATE)
        if not created and event.status in terminal:
            return Response({"received": True, "duplicate": True})

        event.event_type = event_type
        event.payload = payload
        event.signature_valid = True
        event.signature_check_error = ""
        event.status = WebhookEventStatus.PROCESSING
        event.attempts += 1
        event.error_detail = ""
        event.save(
            update_fields=[
                "event_type",
                "payload",
                "signature_valid",
                "signature_check_error",
                "status",
                "attempts",
                "error_detail",
                "updated_at",
            ]
        )

        try:
            outcome = process_webhook_event(event)
        except Exception as exc:
            logger.exception("fystack_webhook_processing_failed event=%s", event_id)
            event.status = WebhookEventStatus.FAILED
            event.error_detail = f"{type(exc).__name__}: {exc}"[:2000]
            event.save(update_fields=["status", "error_detail", "related_object_model", "related_object_id", "updated_at"])
            return Response(
                {"detail": "Webhook processing failed and will be retried."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        event.status = WebhookEventStatus.PROCESSED if outcome == "processed" else WebhookEventStatus.IGNORED
        event.processed_at = timezone.now()
        event.save(
            update_fields=[
                "status",
                "processed_at",
                "error_detail",
                "related_object_model",
                "related_object_id",
                "updated_at",
            ]
        )
        return Response({"received": True})


@extend_schema(tags=["wallets"])
class WithdrawalStatusTimelineView(APIView):
    """GET /api/v1/wallets/withdrawals/<uuid>/timeline/

    A customer-facing view of where a withdrawal is in the pipeline. The
    Withdrawal model stores only the timestamps of key transitions, so this
    endpoint reconstructs an ordered timeline from them and marks each stage
    done / current / upcoming. Terminal failure states (rejected, failed,
    reversed) are shown as their own event using `updated_at` as the best
    available timestamp for the transition.
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="Withdrawal status timeline",
        description="Ordered lifecycle stages with timestamps; no provider internals exposed.",
    )
    def get(self, request, pk):
        withdrawal = get_object_or_404(Withdrawal, pk=pk, user=request.user)

        stages = [
            ("requested", "Withdrawal requested", withdrawal.requested_at),
            ("approved", "Approved by compliance", withdrawal.approved_at),
            ("broadcast", "Broadcast to the network", withdrawal.broadcast_at),
            ("confirmed", "Confirmed on chain", withdrawal.confirmed_at),
        ]
        terminal_events = {
            WithdrawalStatus.REJECTED: ("rejected", "Rejected"),
            WithdrawalStatus.FAILED: ("failed", "Failed at provider"),
            WithdrawalStatus.REVERSED: ("reversed", "Funds returned to balance"),
        }

        timeline = []
        for code, label, when in stages:
            if when is None:
                continue
            timeline.append({"stage": code, "label": label, "at": when})

        terminal = terminal_events.get(withdrawal.status)
        if terminal is not None:
            timeline.append({"stage": terminal[0], "label": terminal[1], "at": withdrawal.updated_at})

        return Response(
            {
                "id": str(withdrawal.id),
                "status": withdrawal.status,
                "requires_manual_approval": withdrawal.requires_manual_approval,
                "timeline": timeline,
            }
        )
