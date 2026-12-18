from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.dashboard"

    def ready(self):
        # Importing the admin module registers the custom AdminSite.
        import apps.dashboard.admin  # noqa: F401
