from django.contrib import admin

from .models import Account, EntryLine, JournalEntry, ReconciliationRun, TrialBalance


class EntryLineInline(admin.TabularInline):
    model = EntryLine
    extra = 0
    readonly_fields = ("account", "asset", "amount", "sequence", "running_balance_after", "memo")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(JournalEntry)
class JournalEntryAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "entry_type",
        "status",
        "description",
        "eur_value",
        "reference_model",
        "idempotency_key",
        "is_balanced_display",
    )
    list_filter = ("entry_type", "status", "fx_currency")
    search_fields = ("idempotency_key", "description", "reference_id")
    date_hierarchy = "created_at"
    readonly_fields = (
        "created_at",
        "updated_at",
        "posted_at",
        "posted_by",
        "reversal_of",
        "reversed_by_entry",
        "request_id",
        "eur_value",
        "fx_rate",
    )
    inlines = (EntryLineInline,)
    actions = ("reverse_entries",)

    @admin.display(boolean=True, description="Balanced")
    def is_balanced_display(self, obj) -> bool:
        return not obj.imbalance_by_asset()

    @admin.action(description="Post reversing entries (immutable correction)")
    def reverse_entries(self, request, queryset):
        from .models import EntryStatus

        count = 0
        for entry in queryset.filter(status=EntryStatus.POSTED, reversed_by_entry__isnull=True):
            entry.reverse(reason="Reversed via admin", posted_by=request.user)
            count += 1
        self.message_user(request, f"Posted {count} reversing entries.")

    def has_delete_permission(self, request, obj=None):
        # Posted entries are statutory records.
        return False


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "account_type",
        "owner_type",
        "asset",
        "normal_balance",
        "balance_cached",
        "enforce_non_negative",
        "status",
        "balance_updated_at",
    )
    list_filter = ("account_type", "owner_type", "status", "enforce_non_negative", "is_system")
    search_fields = ("code", "name", "owner_user__email")
    readonly_fields = ("balance_cached", "balance_updated_at", "version", "created_at", "updated_at")
    autocomplete_fields = ("owner_user",)
    actions = ("refresh_balances",)

    @admin.action(description="Recompute cached balances from posted lines")
    def refresh_balances(self, request, queryset):
        count = 0
        for account in queryset.iterator():
            account.refresh_balance()
            account.save(update_fields=["balance_cached", "balance_updated_at", "updated_at"])
            count += 1
        self.message_user(request, f"Recomputed {count} account balances.")

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and not (obj and obj.is_system)


@admin.register(EntryLine)
class EntryLineAdmin(admin.ModelAdmin):
    list_display = ("entry", "account", "asset", "amount", "direction", "sequence", "running_balance_after")
    list_filter = ("entry__entry_type",)
    search_fields = ("account__code", "entry__idempotency_key")
    readonly_fields = ("entry", "account", "asset", "amount", "sequence", "running_balance_after", "memo")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TrialBalance)
class TrialBalanceAdmin(admin.ModelAdmin):
    list_display = ("as_of", "total_debits", "total_credits", "is_balanced", "accounts_count", "entries_count", "computed_at")
    list_filter = ("is_balanced",)
    date_hierarchy = "as_of"
    readonly_fields = tuple(f.name for f in TrialBalance._meta.fields)


@admin.register(ReconciliationRun)
class ReconciliationRunAdmin(admin.ModelAdmin):
    list_display = ("run_at", "scope", "status", "items_checked", "discrepancies_found", "auto_corrected", "finished_at")
    list_filter = ("scope", "status")
    date_hierarchy = "run_at"
    readonly_fields = ("created_at", "updated_at", "ledger_total", "custody_total", "deltas", "run_at", "finished_at")
    fieldsets = (
        (None, {"fields": ("scope", "status", "period_start", "period_end", "run_at", "finished_at")}),
        ("Totals", {"fields": ("ledger_total", "custody_total", "deltas")}),
        ("Counts", {"fields": ("items_checked", "discrepancies_found", "auto_corrected")}),
        ("Resolution", {"fields": ("resolved_at", "resolved_by", "notes")}),
    )
