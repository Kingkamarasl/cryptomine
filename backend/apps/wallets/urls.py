from django.urls import path

from .views import (
    DepositAddressListView,
    DepositListView,
    FystackWebhookView,
    WithdrawalAddressDetailView,
    WithdrawalAddressListView,
    WithdrawalDetailView,
    WithdrawalListCreateView,
    WithdrawalStatusTimelineView,
)

app_name = "wallets"

urlpatterns = [
    path("deposit-addresses/", DepositAddressListView.as_view(), name="deposit-addresses"),
    path("deposits/", DepositListView.as_view(), name="deposits"),
    path(
        "withdrawals/<uuid:pk>/timeline/",
        WithdrawalStatusTimelineView.as_view(),
        name="withdrawal-timeline",
    ),
    path("withdrawal-addresses/", WithdrawalAddressListView.as_view(), name="withdrawal-addresses"),
    path("withdrawal-addresses/<uuid:pk>/", WithdrawalAddressDetailView.as_view(), name="withdrawal-address"),
    path("withdrawals/", WithdrawalListCreateView.as_view(), name="withdrawals"),
    path("withdrawals/<uuid:pk>/", WithdrawalDetailView.as_view(), name="withdrawal"),
    path("webhooks/fystack/", FystackWebhookView.as_view(), name="fystack-webhook"),
]
