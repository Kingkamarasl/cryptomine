from django.apps import AppConfig


class CommonConfig(AppConfig):
    name = "apps.common"
    label = "common"
    verbose_name = "Common"

    def ready(self):
        # Importing the module registers the production deploy checks.
        from . import checks  # noqa: F401
