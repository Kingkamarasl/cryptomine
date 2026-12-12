from django.urls import path

from .views import (
    HardwareModuleListView,
    MinerSkuListView,
    VirtualMinerDetailView,
    VirtualMinerListView,
    VirtualMinerReportView,
    VirtualMinerTelemetryView,
)

app_name = "miners"

# Public catalogue and miner-detail reads. Purchase and control endpoints live
# under /api/v1/orders/ where the money-moving path is owned.
urlpatterns = [
    path("skus/", MinerSkuListView.as_view(), name="skus"),
    path("modules/", HardwareModuleListView.as_view(), name="modules"),
    path("mine/", VirtualMinerListView.as_view(), name="my-miners"),
    path("<uuid:pk>/", VirtualMinerDetailView.as_view(), name="miner"),
    path("<uuid:pk>/telemetry/", VirtualMinerTelemetryView.as_view(), name="miner-telemetry"),
    path("<uuid:pk>/report/", VirtualMinerReportView.as_view(), name="miner-report"),
]
