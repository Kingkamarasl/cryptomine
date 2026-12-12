from django.urls import path

from .views import (
    ModuleListView,
    OrderCancelView,
    OrderDetailView,
    OrderFulfillView,
    OrderListCreateView,
    OrderPaymentCreateView,
    PromotionListView,
    PromotionValidateView,
    SKUListView,
)

app_name = "orders"

urlpatterns = [
    path("skus/", SKUListView.as_view(), name="skus"),
    path("modules/", ModuleListView.as_view(), name="modules"),
    path("", OrderListCreateView.as_view(), name="orders"),
    path("<uuid:pk>/", OrderDetailView.as_view(), name="order"),
    path("<uuid:pk>/pay/", OrderPaymentCreateView.as_view(), name="order-pay"),
    path("<uuid:pk>/cancel/", OrderCancelView.as_view(), name="order-cancel"),
    path("<uuid:pk>/fulfill/", OrderFulfillView.as_view(), name="order-fulfill"),
    path("promotions/", PromotionListView.as_view(), name="promotions"),
    path("promotions/validate/", PromotionValidateView.as_view(), name="promotion-validate"),
]
