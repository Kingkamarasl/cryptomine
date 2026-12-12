"""Customer-facing order endpoints.

Checkout, order status and payment. Every order is scoped to the authenticated
customer; a customer can never list, pay or cancel another customer's order.

Prices are snapshotted at order creation, so the serialized order is a complete
record of what was agreed. Payment posts a balanced journal entry through the
ledger, so an order that is paid is always reflected in the books.
"""
from decimal import Decimal

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.context import get_request_id
from apps.common.middleware import client_ip
from apps.common.pagination import DefaultPagination
from apps.miners.models import HardwareModule, MinerSku, VirtualMiner
from apps.pricing.models import Asset

from .models import Order, Promotion
from .serializers import (
    OrderCreateSerializer,
    OrderHardwareModuleSerializer,
    OrderMinerSkuSerializer,
    OrderPaymentCreateSerializer,
    OrderPaymentSerializer,
    OrderSerializer,
    PromotionSerializer,
    PromotionValidateSerializer,
)
from .services import (
    InsufficientBalanceError,
    OrderAlreadyPaidError,
    OrderCreationError,
    OrderNotPayableError,
    PromotionInvalidError,
    cancel_order,
    create_order,
    fulfill_order,
    pay_order_with_balance,
)


@extend_schema(tags=["orders"])
class SKUListView(generics.ListAPIView):
    """GET /api/v1/orders/skus/

    Rentable SKUs, public. A visitor needs to see what is for sale before
    registering; only active SKUs are listed.
    """

    serializer_class = OrderMinerSkuSerializer
    permission_classes = (AllowAny,)
    authentication_classes = ()
    pagination_class = None

    @extend_schema(summary="Rentable SKUs", responses={200: OrderMinerSkuSerializer(many=True)})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return MinerSku.objects.filter(is_active=True).order_by("sort_order", "rental_price")


@extend_schema(tags=["orders"])
class ModuleListView(generics.ListAPIView):
    """GET /api/v1/orders/modules/

    Upgrade modules available for purchase, public."""
    serializer_class = OrderHardwareModuleSerializer
    permission_classes = (AllowAny,)
    authentication_classes = ()
    pagination_class = None

    @extend_schema(summary="Upgrade modules", responses={200: OrderHardwareModuleSerializer(many=True)})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return HardwareModule.objects.filter(status="active").order_by("module_type", "sort_order", "price")


@extend_schema(tags=["orders"])
class OrderListCreateView(generics.ListCreateAPIView):
    """GET/POST /api/v1/orders/

    POST creates an order in `AWAITING_PAYMENT` and requires an
    `Idempotency-Key` header, so a double-clicked checkout button cannot
    produce a duplicate charge.
    """

    serializer_class = OrderSerializer
    permission_classes = (IsAuthenticated,
    )
    serializer_class = OrderSerializer
    pagination_class = DefaultPagination
    queryset = Order.objects.none()

    @extend_schema(
        summary="My orders",
        description="Orders placed by the customer, newest first.",
        responses={200: OrderSerializer(many=True)},
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return (
            Order.objects.filter(user=self.request.user)
            .select_related("pay_asset", "sku", "module", "miner")
            .order_by("-created_at")
        )

    @extend_schema(
        summary="Create an order",
        request=OrderCreateSerializer,
        responses={201: OrderSerializer, 200: OrderSerializer},
    )
    def post(self, request):
        payload = OrderCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        user = request.user
        order_type = data["order_type"]

        sku = module = miner = pay_asset = amount = None
        if order_type == "rental":
            sku = get_object_or_404(MinerSku, slug=data["sku"])
        elif order_type == "upgrade":
            module = get_object_or_404(HardwareModule, slug=data["module"])
            miner = get_object_or_404(VirtualMiner, pk=data["miner"])
        elif order_type == "renewal":
            miner = get_object_or_404(VirtualMiner, pk=data["miner"])
        elif order_type == "top_up":
            pay_asset = get_object_or_404(Asset, slug=data["asset"])
            amount = data["amount"]

        order, created = create_order(
            user,
            order_type,
            sku=sku,
            module=module,
            miner=miner,
            term_periods=data["term_periods"],
            quantity=data["quantity"],
            amount=amount,
            pay_asset=pay_asset,
            promotion_code=data.get("promotion_code") or None,
            request_ip=client_ip(request) or None,
            request_id=get_request_id(),
            idempotency_key=request.headers.get("Idempotency-Key", ""),
        )

        serializer = OrderSerializer(order)
        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


@extend_schema(tags=["orders"])
class OrderDetailView(generics.RetrieveAPIView):
    """GET /api/v1/orders/<id>/ - status polling."""

    serializer_class = OrderSerializer
    permission_classes = (IsAuthenticated,
    )
    serializer_class = OrderSerializer
    queryset = Order.objects.none()

    @extend_schema(summary="Order detail", responses={200: OrderSerializer})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return Order.objects.filter(user=self.request.user).select_related("pay_asset", "sku", "module", "miner")


@extend_schema(tags=["orders"])
class OrderPaymentCreateView(APIView):
    """POST /api/v1/orders/<id>/pay/

    Pay an awaiting order from the customer's wallet balance. Posts the ledger
    entry and marks the order PAID.
    """

    permission_classes = (IsAuthenticated,
    )
    serializer_class = OrderSerializer

    @extend_schema(
        summary="Pay an order",
        request=OrderPaymentCreateSerializer,
        responses={201: OrderPaymentSerializer, 200: OrderPaymentSerializer},
    )
    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk, user=request.user)
        payload = OrderPaymentCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        try:
            payment = pay_order_with_balance(order, request.user)
        except OrderAlreadyPaidError:
            existing = order.payments.filter(status="succeeded").first()
            return Response(OrderPaymentSerializer(existing).data, status=status.HTTP_200_OK)
        except OrderNotPayableError as exc:
            return Response(
                {"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
                status=exc.status_code or status.HTTP_400_BAD_REQUEST,
            )
        except InsufficientBalanceError as exc:
            return Response(
                {"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Replay is identified by an existing succeeded payment. Return 200;
        # only the first call returns 201.
        if hasattr(order, "status") and str(order.status) == "paid":
            existing = order.payments.filter(status="succeeded").first()
            if existing:
                return Response(OrderPaymentSerializer(existing).data, status=status.HTTP_200_OK)
        return Response(OrderPaymentSerializer(payment).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["orders"])
class OrderCancelView(APIView):
    """POST /api/v1/orders/<id>/cancel/

    Cancel an awaiting order, or refund a paid one through the ledger.
    """

    permission_classes = (IsAuthenticated,
    )
    serializer_class = OrderSerializer

    @extend_schema(
        summary="Cancel an order",
        responses={200: OrderSerializer, 409: None},
    )
    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk, user=request.user)
        reason = request.data.get("reason", "") if isinstance(request.data, dict) else ""
        try:
            order = cancel_order(order, request.user, reason=reason)
        except OrderCreationError as exc:
            return Response(
                {"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(OrderSerializer(order).data)


@extend_schema(tags=["orders"])
class OrderFulfillView(APIView):
    """POST /api/v1/orders/<id>/fulfill/ - staff-only fulfilment.

    Marks a paid order fulfilled and provisions the VirtualMiner for rentals.
    """

    permission_classes = (IsAuthenticated,
    )
    serializer_class = OrderSerializer

    @extend_schema(
        summary="Fulfill an order",
        responses={200: OrderSerializer},
    )
    def post(self, request, pk):
        if not request.user.is_staff:
            return Response(
                {"error": {"code": "permission_denied", "message": "Staff only."}},
                status=status.HTTP_403_FORBIDDEN,
            )
        # Fulfilment moves paid value into earning contracts: same MFA bar as
        # every other staff money action in the backoffice.
        if not request.user.mfa_enabled:
            return Response(
                {"error": {"code": "mfa_required", "message": "Staff two-factor authentication is required."}},
                status=status.HTTP_403_FORBIDDEN,
            )
        order = get_object_or_404(Order, pk=pk)
        try:
            order = fulfill_order(order)
        except OrderNotPayableError as exc:
            return Response(
                {"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(OrderSerializer(order).data)


@extend_schema(tags=["orders"])
class PromotionListView(generics.ListAPIView):
    """GET /api/v1/orders/promotions/ - currently active promotion codes."""

    serializer_class = PromotionSerializer
    permission_classes = (AllowAny,)
    authentication_classes = ()
    pagination_class = None

    @extend_schema(summary="Active promotions", responses={200: PromotionSerializer(many=True)})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        # Personal referral codes (and their budgets) are never public.
        return Promotion.objects.filter(is_active=True, status="active", is_referral_code=False)


@extend_schema(tags=["orders"])
class PromotionValidateView(APIView):
    """POST /api/v1/orders/promotions/validate/

    Check whether a promotion code applies to a prospective order before the
    order is created. Returns the discount that would be applied.
    """

    permission_classes = (IsAuthenticated,
    )
    serializer_class = OrderSerializer

    @extend_schema(
        summary="Validate a promotion code",
        request=PromotionValidateSerializer,
        responses={200: PromotionSerializer},
    )
    def post(self, request):
        payload = PromotionValidateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        try:
            promotion = Promotion.objects.get(code=data["code"])
        except Promotion.DoesNotExist:
            raise PromotionInvalidError(details={"reason": "unknown_code"}) from None

        sku = None
        if data.get("sku"):
            sku = MinerSku.objects.filter(slug=data["sku"]).first()

        from .services import _validate_promotion
        _validate_promotion(request.user, promotion, data["order_type"], sku, Decimal(data["amount"]))

        return Response(PromotionSerializer(promotion).data)
