from django.contrib.admin import AdminSite

from .utils import get_dashboard_context


class DashboardAdminSite(AdminSite):
    site_header = "CryptoMine Dashboard"
    site_title = "CryptoMine"
    index_title = "Operations, compliance review and fleet control"

    def index(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context["metrics"] = get_dashboard_context()
        return super().index(request, extra_context=extra_context)


dashboard_site = DashboardAdminSite(name="dashboard")
