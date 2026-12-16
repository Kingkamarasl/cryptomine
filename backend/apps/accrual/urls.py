from django.urls import path

from .views import (
    EarningsView,
    EpochAccrualsView,
    EpochDetailView,
    EpochListView,
    ProjectionListView,
    ShortfallListView,
)

app_name = "accrual"

urlpatterns = [
    path("epochs/", EpochListView.as_view(), name="epoch-list"),
    path("epochs/<uuid:pk>/", EpochDetailView.as_view(), name="epoch-detail"),
    path("epochs/<uuid:pk>/accruals/", EpochAccrualsView.as_view(), name="epoch-accruals"),
    path("earnings/", EarningsView.as_view(), name="earnings"),
    path("projections/", ProjectionListView.as_view(), name="projections"),
    path("shortfalls/", ShortfallListView.as_view(), name="shortfalls"),
]
