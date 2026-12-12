from django.apps import AppConfig


class KycConfig(AppConfig):
    name = "apps.kyc"
    label = "kyc"
    verbose_name = "KYC & Compliance"

    def ready(self):
        # Connects the `user_registered` and `user_verification_changed`
        # receivers that create consent records and recompute the user's tier.
        from . import (
            services,  # noqa: F401
            tasks,  # noqa: F401
        )
