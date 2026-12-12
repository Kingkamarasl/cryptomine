from django.contrib import admin, messages

from .models import (
    CustodyApiCall,
    CustodyWallet,
    Deposit,
    DepositAddress,
    TravelRuleRecord,
    WalletBalanceSnapshot,
    WebhookEvent,
    Withdrawal,
    WithdrawalAddress,
    WithdrawalStatus,
)
from .services import (
    approve_withdrawal as approve_withdrawal_service,
)
from .services import (
    reject_withdrawal as reject_withdrawal_service,
)
from .services import (
    submit_withdrawal,
)


@admin.register(CustodyWallet)
class CustodyWalletAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "purpose",
        "owner_user",
        "fystack_wallet_id",
        "fystack_wallet_type",
        "status",
        "gas_sponsorship_enabled",
        "last_balance_sync_at",
    )
    list_filter = ("purpose", "status", "fystack_wallet_type", "gas_sponsorship_enabled")
    search_fields = ("owner_user__email", "fystack_wallet_id", "label")
    autocomplete_fields = ("owner_user",)
    readonly_fields = ("raw_create_response", "creation_requested_at", "fystack_confirmed_at", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("owner_user", "purpose", "label", "status", "deposits_enabled", "withdrawals_enabled")}),
        (
            "Fystack",
            {
                "fields": (
                    "fystack_wallet_id",
                    "fystack_wallet_type",
                    "fystack_wallet_purpose",
                    "sweep_task_id",
                    "gas_sponsorship_enabled",
                    "creation_requested_at",
                    "fystack_confirmed_at",
                    "last_balance_sync_at",
                    "raw_create_response",
                    "error_detail",
                )
            },
        ),
    )


class DepositAddressInline(admin.TabularInline):
    model = DepositAddress
    extra = 0
    fields = ("asset", "address", "address_type", "is_primary", "is_active", "total_deposits", "total_received")
    readonly_fields = ("address", "address_type", "total_deposits", "total_received", "qr_code_url", "raw_response")


@admin.register(Deposit)
class DepositAdmin(admin.ModelAdmin):
    list_display = (
        "first_seen_at",
        "user",
        "asset",
        "amount",
        "confirmations",
        "confirmations_required",
        "status",
        "is_sandbox",
        "credited_at",
        "tx_hash_short",
    )
    list_filter = ("status", "detected_via", "is_sandbox", "requires_review", "asset")
    search_fields = ("user__email", "tx_hash", "idempotency_key", "fystack_event_id")
    date_hierarchy = "first_seen_at"
    autocomplete_fields = ("user",)
    readonly_fields = (
        "created_at",
        "updated_at",
        "first_seen_at",
        "confirmed_at",
        "credited_at",
        "ledger_entry",
        "idempotency_key",
        "fystack_event_id",
    )
    actions = ("flag_for_review",)

    @admin.display(description="Tx hash")
    def tx_hash_short(self, obj) -> str:
        return f"{obj.tx_hash[:10]}...{obj.tx_hash[-6:]}" if len(obj.tx_hash) > 18 else obj.tx_hash

    @admin.action(description="Flag selected deposits for compliance review")
    def flag_for_review(self, request, queryset):
        updated = queryset.update(requires_review=True)
        self.message_user(request, f"{updated} deposits flagged for review.")

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Withdrawal)
class WithdrawalAdmin(admin.ModelAdmin):
    """The approval queue for outbound transfers.

    Approving a withdrawal is the point at which customer funds irreversibly
    leave the platform, so the admin records who approved it, when, at what KYC
    tier, and whether the travel rule was satisfied first.
    """

    list_display = (
        "requested_at",
        "user",
        "asset",
        "amount",
        "total_debited",
        "eur_value",
        "status",
        "travel_rule_required",
        "requires_manual_approval",
        "approved_by",
        "confirmed_at",
    )
    list_filter = ("status", "travel_rule_required", "requires_manual_approval", "asset")
    search_fields = ("user__email", "destination_address", "tx_hash", "idempotency_key")
    date_hierarchy = "requested_at"
    autocomplete_fields = ("user",)
    readonly_fields = (
        "created_at",
        "updated_at",
        "status",
        "requested_at",
        "approved_at",
        "approved_by",
        "broadcast_at",
        "confirmed_at",
        "wallet",
        "ledger_entry",
        "settlement_entry",
        "reversal_entry",
        "idempotency_key",
        "fystack_withdrawal_id",
        "fystack_transaction_id",
        "request_id",
        "eur_value",
        "kyc_tier_at_request",
    )
    inlines = []
    actions = ("approve_and_submit", "retry_submission", "reject_and_release")
    fieldsets = (
        (None, {"fields": ("user", "asset", "status", "amount", "network_fee", "platform_fee", "total_debited", "eur_value")}),
        ("Destination", {"fields": ("destination_address", "address_type", "address")}),
        (
            "Compliance",
            {
                "fields": (
                    "kyc_tier_at_request",
                    "travel_rule_required",
                    "requires_manual_approval",
                    "risk_score",
                    "risk_flags",
                    "mfa_verified_at",
                    "requested_ip",
                )
            },
        ),
        (
            "Approval & broadcast",
            {
                "fields": (
                    "requested_at",
                    "approved_at",
                    "approved_by",
                    "broadcast_at",
                    "confirmed_at",
                    "rejection_reason",
                    "fystack_transaction_id",
                    "tx_hash",
                )
            },
        ),
        (
            "Ledger",
            {
                "fields": (
                    "ledger_entry",
                    "settlement_entry",
                    "reversal_entry",
                    "fystack_withdrawal_id",
                    "idempotency_key",
                    "request_id",
                    "notes",
                )
            },
        ),
    )

    @admin.action(description="Approve selected withdrawals and submit to custody")
    def approve_and_submit(self, request, queryset):
        """Record the approver, then hand each row to the provider.

        The status update is a conditional UPDATE, not a read-then-write, so two
        admins acting at once cannot both approve the same row and pay twice.
        Submission itself is safe to retry: the withdrawal UUID is the provider
        idempotency key.
        """
        approved = 0
        first_approvals = 0
        skipped = 0
        for withdrawal in queryset:
            try:
                _row, submitted = approve_withdrawal_service(withdrawal, request.user)
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the batch
                skipped += 1
                self.message_user(
                    request,
                    f"Withdrawal {withdrawal.pk}: {exc}",
                    messages.WARNING,
                )
                continue
            if submitted:
                approved += 1
            else:
                first_approvals += 1

        if approved:
            self.message_user(request, f"{approved} withdrawal(s) approved and submitted.", messages.SUCCESS)
        if first_approvals:
            self.message_user(
                request,
                f"{first_approvals} withdrawal(s) received a first approval and await a different second approver.",
                messages.INFO,
            )
        if skipped:
            self.message_user(request, f"{skipped} withdrawal(s) could not be processed.", messages.WARNING)

    @admin.action(description="Retry submission of approved withdrawals")
    def retry_submission(self, request, queryset):
        """Resend approved rows whose earlier provider call ended ambiguously.

        Fystack receives the withdrawal UUID as X-Idempotency-Key, so a retry
        cannot create a second payout even if the first attempt actually landed.
        """
        retried = 0
        skipped = 0
        for withdrawal in queryset:
            if withdrawal.status != WithdrawalStatus.APPROVED:
                skipped += 1
                continue
            submit_withdrawal(withdrawal)
            retried += 1

        if retried:
            self.message_user(request, f"{retried} withdrawal(s) resubmitted.", messages.SUCCESS)
        if skipped:
            self.message_user(
                request,
                f"{skipped} withdrawal(s) were not in the approved state and were skipped.",
                messages.WARNING,
            )

    @admin.action(description="Reject selected withdrawals and release held funds")
    def reject_and_release(self, request, queryset):
        rejected = 0
        skipped = 0
        for withdrawal in queryset:
            if withdrawal.status != WithdrawalStatus.PENDING_APPROVAL:
                skipped += 1
                continue
            try:
                reject_withdrawal_service(
                    withdrawal,
                    request.user,
                    "Rejected in the backoffice.",
                )
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the batch
                skipped += 1
                self.message_user(request, f"Withdrawal {withdrawal.pk}: {exc}", messages.WARNING)
                continue
            rejected += 1

        if rejected:
            self.message_user(request, f"{rejected} withdrawal(s) rejected and funds released.", messages.SUCCESS)
        if skipped:
            self.message_user(request, f"{skipped} withdrawal(s) were not awaiting approval or failed.", messages.WARNING)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TravelRuleRecord)
class TravelRuleRecordAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "originator_name",
        "beneficiary_name",
        "asset",
        "amount",
        "eur_value",
        "beneficiary_is_self_hosted",
        "transmission_status",
        "transmitted_at",
    )
    list_filter = ("transmission_status", "beneficiary_is_self_hosted", "protocol")
    search_fields = ("originator_name", "beneficiary_name", "beneficiary_account", "counterparty_message_id")
    readonly_fields = ("created_at", "updated_at", "raw_payload")

    def has_delete_permission(self, request, obj=None):
        # Transfer data has its own retention duty, independent of the withdrawal.
        return False


@admin.register(WithdrawalAddress)
class WithdrawalAddressAdmin(admin.ModelAdmin):
    list_display = ("added_at", "user", "asset", "label", "address_short", "is_whitelisted", "cooldown_until", "is_active")
    list_filter = ("is_whitelisted", "is_active", "asset")
    search_fields = ("user__email", "address", "label")
    autocomplete_fields = ("user",)

    @admin.display(description="Address")
    def address_short(self, obj) -> str:
        return f"{obj.address[:10]}...{obj.address[-6:]}"


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ("received_at", "provider", "event_type", "event_id_short", "signature_valid", "status", "attempts")
    list_filter = ("provider", "event_type", "status", "signature_valid")
    search_fields = ("event_id", "related_object_id")
    date_hierarchy = "received_at"
    readonly_fields = tuple(f.name for f in WebhookEvent._meta.fields)

    @admin.display(description="Event id")
    def event_id_short(self, obj) -> str:
        return obj.event_id[:16]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CustodyApiCall)
class CustodyApiCallAdmin(admin.ModelAdmin):
    list_display = ("created_at", "method", "endpoint", "status_code", "latency_ms", "succeeded", "is_signing_call", "initiated_by")
    list_filter = ("succeeded", "is_signing_call", "method")
    search_fields = ("endpoint", "request_id", "error_detail")
    date_hierarchy = "created_at"
    readonly_fields = tuple(f.name for f in CustodyApiCall._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WalletBalanceSnapshot)
class WalletBalanceSnapshotAdmin(admin.ModelAdmin):
    list_display = ("snapshot_at", "wallet", "asset", "confirmed_balance", "unconfirmed_balance", "eur_value", "source")
    list_filter = ("asset", "source")
    search_fields = ("wallet__fystack_wallet_id",)
    date_hierarchy = "snapshot_at"
    readonly_fields = tuple(f.name for f in WalletBalanceSnapshot._meta.fields)


@admin.register(DepositAddress)
class DepositAddressAdmin(admin.ModelAdmin):
    list_display = ("created_at", "wallet", "asset", "address", "address_type", "is_primary", "is_active", "total_deposits")
    list_filter = ("address_type", "is_primary", "is_active", "asset")
    search_fields = ("address", "wallet__fystack_wallet_id")
    readonly_fields = ("qr_code_url", "raw_response", "total_deposits", "total_received", "created_at", "updated_at")
