from django.contrib.auth import get_user_model
from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator
from django.shortcuts import render

from apps.accounts.models import UserStatus

User = get_user_model()


@staff_member_required
def user_dashboard(request):
    """Render a dashboard page listing users with stats."""
    page_number = request.GET.get("page", 1)
    users = User.objects.select_related("referred_by").order_by("-created_at")
    paginator = Paginator(users, 25)  # 25 users per page
    user_page = paginator.get_page(page_number)

    context = {
        "users": user_page.object_list,
        "page": user_page,
        "paginator": paginator,
        "total_users": User.objects.count(),
        "active_users": User.objects.filter(status=UserStatus.ACTIVE).count(),
    }
    return render(request, "dashboard/users/index.html", context)
