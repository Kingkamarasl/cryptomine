from django.urls import path

from . import views

urlpatterns = [
    path("users/", views.user_dashboard, name="user_dashboard"),
]
