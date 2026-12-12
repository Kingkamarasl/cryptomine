from django.urls import path

from .views import (
    FleetStatusView,
    PoolPayoutListView,
    PoolPayoutWebhookView,
    RigControlView,
    RigFaultView,
    RigTelemetryHistoryView,
    RigTelemetryIngestView,
)

app_name = "fleet"

# Public fleet-transparency endpoints. Publishing these is deliberate: a
# self-operated fleet can evidence its output, and that evidence is what
# separates the platform from an unverifiable yield promise.
urlpatterns = [
    path("status/", FleetStatusView.as_view(), name="status"),
    path("payouts/", PoolPayoutListView.as_view(), name="payouts"),
    # Staff-only rig operating controls (simulated fleet physics).
    path(
        "rigs/<uuid:pk>/controls/",
        RigControlView.as_view(),
        name="rig-controls",
    ),
    # Signed push ingestion. Must precede the generic <str:action> fault route.
    path(
        "rigs/<uuid:pk>/telemetry-ingest/",
        RigTelemetryIngestView.as_view(),
        name="rig-telemetry-ingest",
    ),
    path(
        "pools/<uuid:pk>/payout-webhook/",
        PoolPayoutWebhookView.as_view(),
        name="pool-payout-webhook",
    ),
    path(
        "rigs/<uuid:pk>/<str:action>/",
        RigFaultView.as_view(),
        name="rig-fault",
    ),
    path(
        "rigs/<uuid:pk>/telemetry/",
        RigTelemetryHistoryView.as_view(),
        name="rig-telemetry",
    ),
]
