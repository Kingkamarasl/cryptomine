from django.urls import path

from .views import (
    ConsentListView,
    ConsentWithdrawView,
    DocumentUploadView,
    SelfieUploadView,
    SourceOfFundsView,
    VerificationCaseCreateView,
    VerificationCaseDetailView,
    VerificationCaseListView,
    VerificationStatusView,
)

app_name = "kyc"

urlpatterns = [
    path("status/", VerificationStatusView.as_view(), name="status"),
    path("cases/", VerificationCaseListView.as_view(), name="case-list"),
    path("cases/submit/", VerificationCaseCreateView.as_view(), name="case-submit"),
    path("cases/<uuid:pk>/", VerificationCaseDetailView.as_view(), name="case-detail"),
    path("cases/<uuid:pk>/documents/", DocumentUploadView.as_view(), name="case-documents"),
    path("cases/<uuid:pk>/selfie/", SelfieUploadView.as_view(), name="case-selfie"),
    path("cases/<uuid:pk>/source-of-funds/", SourceOfFundsView.as_view(), name="case-source-of-funds"),
    path("consents/", ConsentListView.as_view(), name="consent-list"),
    path("consents/<str:purpose>/withdraw/", ConsentWithdrawView.as_view(), name="consent-withdraw"),
]
