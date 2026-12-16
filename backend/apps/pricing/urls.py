from django.urls import path

from .views import AssetListView, PriceFeedView

app_name = "pricing"

urlpatterns = [
    path("assets/", AssetListView.as_view(), name="assets"),
    path("feed/", PriceFeedView.as_view(), name="price-feed"),
]
