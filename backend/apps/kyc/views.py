"""Customer-facing KYC endpoints.

Every queryset is scoped to `request.user`, and the case-detail view re-checks
ownership in `get_object` rather than relying on the filter alone - a guessable
UUID should not be the only thing standing between one customer's passport and
another.

Review decisions are *not* exposed here. Approval, rejection and escalation
happen in the Django admin (and later the backoffice API) so that the customer
surface cannot become a path to self-approval.
"""
import logging

from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import TierLimit
from apps.accounts.permissions import IsAccountActive
from apps.accounts.throttles import KycUploadThrottle
from apps.common.platform_settings import travel_rule_threshold_eur

from . import services
from .models import CaseStatus, ConsentPurpose, LivenessCheckStatus, ProcessingConsent, VerificationCase
from .serializers import (
    DocumentUploadSerializer,
    ProcessingConsentSerializer,
    SelfieUploadSerializer,
    SourceOfFundsSerializer,
    SubmitCaseSerializer,
    VerificationCaseListSerializer,
    VerificationCaseSerializer,
    VerificationStatusSerializer,
)

logger = logging.getLogger("apps.kyc.views")


class OwnCaseMixin:
    """Restricts a case-scoped view to the requesting user's own cases."""

    def get_case(self) -> VerificationCase:
        return get_object_or_404(VerificationCase, pk=self.kwargs["pk"], user=self.request.user)


@extend_schema(tags=["kyc"])
class VerificationStatusView(APIView):
    permission_classes = (IsAuthenticated, IsAccountActive)
    throttle_classes = ()

    @extend_schema(summary="Verification status", responses={200: VerificationStatusSerializer})
    def get(self, request):
        user = request.user
        cases = VerificationCase.objects.filter(user=user).prefetch_related(
            "documents", "liveness_checks", "sanctions_screens", "review_actions"
        )

        active = (
            cases.exclude(status__in=(CaseStatus.APPROVED, CaseStatus.NOT_STARTED, CaseStatus.CANCELLED))
            .order_by("-tier", "-created_at")
            .first()
        )
        approved = cases.filter(status=CaseStatus.APPROVED).order_by("-tier", "-decided_at").first()

        next_limit = TierLimit.objects.filter(tier=user.kyc_tier + 1, is_active=True).first()
        requirements: list[str] = []
        if next_limit is not None:
            for flag, label in (
                ("requires_email_verification", "email_verification"),
                ("requires_phone_verification", "phone_verification"),
                ("requires_identity_document", "identity_document"),
                ("requires_liveness_check", "liveness_check"),
                ("requires_proof_of_address", "proof_of_address"),
                ("requires_source_of_funds", "source_of_funds"),
                ("requires_enhanced_due_diligence", "enhanced_due_diligence"),
            ):
                if getattr(next_limit, flag):
                    requirements.append(label)

        return Response(
            {
                "tier": user.kyc_tier,
                "email_verified": user.email_verified_at is not None,
                "phone_verified": user.phone_verified_at is not None,
                "active_case": VerificationCaseSerializer(active).data if active else None,
                "approved_case": VerificationCaseSerializer(approved).data if approved else None,
                "next_tier": next_limit.tier if next_limit else None,
                "next_tier_label": next_limit.label if next_limit else "",
                "next_tier_requirements": requirements,
                "retention_years": settings.COMPLIANCE["KYC_RETENTION_YEARS"],
                "travel_rule_threshold_eur": travel_rule_threshold_eur(),
                "can_withdraw": user.can_withdraw,
            }
        )


@extend_schema(tags=["kyc"])
class VerificationCaseListView(generics.ListAPIView):
    serializer_class = VerificationCaseListSerializer
    permission_classes = (IsAuthenticated, IsAccountActive)
    throttle_classes = ()
    # Explicit empty queryset: drf-spectacular evaluates `get_queryset()` during
    # schema generation with an AnonymousUser, which would otherwise raise on
    # the UUID lookup.
    queryset = VerificationCase.objects.none()

    @extend_schema(summary="List my verification cases", responses={200: VerificationCaseListSerializer(many=True)})
    def get_queryset(self):
        return VerificationCase.objects.filter(user=self.request.user).order_by("-tier", "-created_at")


@extend_schema(tags=["kyc"])
class VerificationCaseCreateView(APIView):
    """Create or resubmit a case for a tier.

    One open case per tier: resubmitting after a rejection updates the existing
    case and increments `resubmission_count`, rather than starting a parallel
    history a reviewer would have to reconcile.
    """

    permission_classes = (IsAuthenticated, IsAccountActive)
    throttle_classes = ()

    @extend_schema(
        summary="Submit identity details",
        request=SubmitCaseSerializer,
        responses={200: VerificationCaseSerializer},
    )
    def post(self, request):
        serializer = SubmitCaseSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        case = services.get_or_create_case(request.user, data["tier"])
        case = services.submit_case(
            case,
            legal_name=data["legal_name"],
            date_of_birth=data["date_of_birth"],
            nationality=data["nationality"],
            country_of_residence=data["country_of_residence"],
            address={
                "line1": data.get("address_line1", ""),
                "line2": data.get("address_line2", ""),
                "city": data.get("city", ""),
                "postcode": data.get("postcode", ""),
            },
        )
        return Response(VerificationCaseSerializer(case).data)


@extend_schema(tags=["kyc"])
class VerificationCaseDetailView(OwnCaseMixin, generics.RetrieveAPIView):
    serializer_class = VerificationCaseSerializer
    permission_classes = (IsAuthenticated, IsAccountActive)
    throttle_classes = ()
    lookup_field = "pk"

    def get_object(self):
        case = self.get_case()
        if case.user_id != self.request.user.pk:
            raise Http404
        return case

    @extend_schema(summary="Case detail", responses={200: VerificationCaseSerializer})
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


@extend_schema(tags=["kyc"])
class DocumentUploadView(OwnCaseMixin, APIView):
    parser_classes = (MultiPartParser, FormParser)
    permission_classes = (IsAuthenticated, IsAccountActive)
    throttle_classes = (KycUploadThrottle,)

    @extend_schema(
        summary="Upload an identity document",
        request=DocumentUploadSerializer,
        responses={201: VerificationCaseSerializer},
    )
    def post(self, request, pk):
        case = self.get_case()
        if case.status == CaseStatus.APPROVED:
            return Response(
                {"error": {"code": "case_closed", "message": "An approved case cannot accept new documents.", "details": {}}},
                status=status.HTTP_409_CONFLICT,
            )

        serializer = DocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        document = services.register_document(
            case,
            document_type=data["document_type"],
            uploaded_file=data["file"],
            issuing_country=data.get("issuing_country", ""),
            document_number=data.get("document_number", ""),
            full_name=data.get("full_name_on_document", ""),
            date_of_birth=data.get("date_of_birth_on_document"),
            expiry_date=data.get("expiry_date"),
        )
        logger.info("document_uploaded case=%s doc=%s type=%s", case.pk, document.pk, document.document_type)

        case.refresh_from_db()
        return Response(VerificationCaseSerializer(case).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["kyc"])
class SelfieUploadView(OwnCaseMixin, APIView):
    parser_classes = (MultiPartParser, FormParser)
    permission_classes = (IsAuthenticated, IsAccountActive)
    throttle_classes = (KycUploadThrottle,)

    @extend_schema(
        summary="Upload a liveness selfie",
        request=SelfieUploadSerializer,
        responses={201: VerificationCaseSerializer},
    )
    def post(self, request, pk):
        case = self.get_case()
        serializer = SelfieUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Attempt count is recorded so a reviewer can see how many times this has
        # been tried - repeated failures are a fraud signal worth surfacing.
        services.record_liveness(
            case,
            status=LivenessCheckStatus.PENDING,
            selfie_image=serializer.validated_data["file"],
            attempts=case.liveness_checks.count() + 1,
        )

        case.refresh_from_db()
        return Response(VerificationCaseSerializer(case).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["kyc"])
class SourceOfFundsView(OwnCaseMixin, APIView):
    permission_classes = (IsAuthenticated, IsAccountActive)
    throttle_classes = ()

    @extend_schema(
        summary="Declare source of funds",
        request=SourceOfFundsSerializer,
        responses={201: SourceOfFundsSerializer},
    )
    def post(self, request, pk):
        case = self.get_case()
        serializer = SourceOfFundsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sof = services.record_source_of_funds(case, **serializer.validated_data)
        return Response(SourceOfFundsSerializer(sof).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["kyc"])
class ConsentListView(generics.ListAPIView):
    serializer_class = ProcessingConsentSerializer
    permission_classes = (IsAuthenticated,)
    throttle_classes = ()
    pagination_class = None
    queryset = ProcessingConsent.objects.none()

    @extend_schema(summary="My recorded consents", responses={200: ProcessingConsentSerializer(many=True)})
    def get_queryset(self):
        return ProcessingConsent.objects.filter(user=self.request.user).order_by("purpose")


@extend_schema(tags=["kyc"])
class ConsentWithdrawView(APIView):
    """Withdraw marketing consent.

    Only marketing and analytics can be withdrawn. Identity verification and AML
    monitoring rest on a legal-obligation basis, not consent, so withdrawing
    consent does not and cannot stop that processing - and pretending otherwise
    would mislead the customer about what happens to their data.
    """

    permission_classes = (IsAuthenticated,)
    throttle_classes = ()
    WITHDRAWABLE = {ConsentPurpose.MARKETING, ConsentPurpose.ANALYTICS}

    @extend_schema(
        summary="Withdraw consent for a purpose",
        request=None,
        responses={200: ProcessingConsentSerializer(many=True)},
    )
    def post(self, request, purpose: str):
        if purpose not in self.WITHDRAWABLE:
            return Response(
                {
                    "error": {
                        "code": "consent_not_withdrawable",
                        "message": (
                            f"'{purpose}' is processed under a legal obligation and cannot be withdrawn. "
                            "You may still request erasure; we will tell you in writing what must be retained."
                        ),
                        "details": {"purpose": purpose},
                    }
                },
                status=status.HTTP_409_CONFLICT,
            )

        from django.utils import timezone

        from apps.accounts.signals import marketing_consent_changed

        updated = ProcessingConsent.objects.filter(user=request.user, purpose=purpose).update(
            granted=False, withdrawn_at=timezone.now()
        )
        if purpose == ConsentPurpose.MARKETING:
            request.user.marketing_consent = False
            request.user.save(update_fields=["marketing_consent", "updated_at"])
            marketing_consent_changed.send(sender=type(request.user), user=request.user, granted=False)

        logger.info("consent_withdrawn user=%s purpose=%s rows=%s", request.user.pk, purpose, updated)
        queryset = ProcessingConsent.objects.filter(user=request.user).order_by("purpose")
        return Response(ProcessingConsentSerializer(queryset, many=True).data)
