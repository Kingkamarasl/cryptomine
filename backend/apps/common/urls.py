from django.urls import path

from .views import NoticeAcknowledgeView, NoticeListView, PlatformMetaView

app_name = "common"

urlpatterns = [
    path("meta/", PlatformMetaView.as_view(), name="platform-meta"),
    path("notices/", NoticeListView.as_view(), name="notice-list"),
    path("notices/<uuid:pk>/acknowledge/", NoticeAcknowledgeView.as_view(), name="notice-acknowledge"),
]
