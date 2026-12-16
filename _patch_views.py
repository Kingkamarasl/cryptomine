"""One-shot patch script: adds User 360 GET, bulk actions, landing content views."""
import io

P = 'backend/apps/backoffice/views.py'
src = open(P).read()

# ---------------------------------------------------------------- landing + helpers
LANDING_BLOCK = '''LANDING_CONTENT_KEY = "landing.content"


def _landing_defaults():
    """Fallback copy mirroring the shipped Landing.tsx constants."""
    return {
        "hero_badge": "",
        "hero_title": "",
        "hero_title_accent": "",
        "hero_subtitle": "",
        "steps": [],
        "transparency": [],
        "security": [],
    }


def _landing_content():
    stored = get_platform_setting(LANDING_CONTENT_KEY, None)
    merged = _landing_defaults()
    if isinstance(stored, dict):
        for key in list(merged):
            value = stored.get(key)
            if value not in (None, ""):
                merged[key] = value
    return merged


class CpanelLandingContentView(CpanelAPIView):
    """Admin-editable landing page copy.

    Stored as a JSON PlatformSetting (`landing.content`). Marketing copy is not
    money movement, so single-author edit + audit log is sufficient; every save
    records before/after state in StaffAction. The public side reads it through
    GET /api/v1/meta/ -> marketing.
    """

    permission_classes = (IsStaff,)

    def get(self, request):
        row = PlatformSetting.objects.filter(key=LANDING_CONTENT_KEY).first()
        meta = {}
        if row is not None:
            meta = {
                "description": row.description,
                "updated_at": row.updated_at,
                "is_active": row.is_active,
            }
        return Response({"content": _landing_content(), "meta": meta})

    def patch(self, request):
        incoming = LandingContentSerializer(data=request.data or {})
        incoming.is_valid(raise_exception=True)
        updates = dict(incoming.validated_data)
        if not updates:
            return Response(
                {"error": {"code": "empty_payload", "message": "No fields to save.", "details": {}}},
                status=400,
            )
        reason = str(request.data.get("reason", "") or "").strip()[:255] or "Landing content update"

        current = _landing_content()
        before = dict(current)
        current.update(updates)
        payload = json.dumps(current, separators=(",", ":"))

        row, created = PlatformSetting.objects.get_or_create(
            key=LANDING_CONTENT_KEY,
            defaults={
                "value": payload,
                "value_type": "json",
                "category": "marketing",
                "description": "Editable landing-page copy shown on the public marketing site.",
            },
        )
        if not created:
            row.value = payload
            row.save(update_fields=["value", "updated_at"])
        invalidate_platform_setting(LANDING_CONTENT_KEY)

        from django.core.cache import cache as django_cache

        django_cache.delete("platform-meta")

        audit(
            request,
            category=StaffActionCategory.CONFIG,
            action="landing.content_update",
            target_model="backoffice.PlatformSetting",
            target_id=str(row.pk),
            before=before,
            after=current,
            reason=reason,
        )
        return Response({"content": current, "key": LANDING_CONTENT_KEY})


'''

# Insert landing block right before the users detail view.
anchor = "class CpanelUserDetailView(CpanelAPIView):"
assert src.count(anchor) == 1
src = src.replace(anchor, LANDING_BLOCK + anchor, 1)

# ---------------------------------------------------------------- user 360 GET
old_head = """class CpanelUserDetailView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def patch(self, request, user_id):"""
assert old_head in src

GET_METHOD = '''class CpanelUserDetailView(CpanelAPIView):
    permission_classes = (IsStaff,)

    def get(self, request, user_id):
        """Customer 360: profile, balances, miners, orders, ledger history, KYC, security."""
        from apps.accounts.models import SecurityEvent
        from apps.kyc.models import VerificationCase
        from apps.ledger.models import Account, EntryLine
        from apps.orders.models import Order
        from apps.wallets.models import Deposit

        user_row = User.objects.filter(pk=user_id).first()
        if user_row is None:
            return Response({"error": {"code": "not_found", "message": "User not found.", "details": {}}}, status=404)

        profile = {
            "id": str(user_row.pk),
            "email": user_row.email,
            "display_name": user_row.display_name,
            "phone": user_row.phone,
            "status": user_row.status,
            "kyc_tier": user_row.kyc_tier,
            "mfa_enabled": user_row.mfa_enabled,
            "risk_score": user_row.risk_score,
            "country_of_residence": user_row.country_of_residence,
            "is_staff": user_row.is_staff,
            "is_superuser": user_row.is_superuser,
            "can_withdraw": user_row.can_withdraw,
            "can_rent": user_row.can_rent,
            "withdrawal_lock_until": user_row.withdrawal_lock_until,
            "email_verified_at": user_row.email_verified_at,
            "created_at": user_row.created_at,
            "last_login": user_row.last_login,
            "last_login_ip": user_row.last_login_ip,
            "login_count": user_row.login_count,
            "internal_notes": user_row.internal_notes,
            "suspended_reason": user_row.suspended_reason,
            "referral_code": user_row.referral_code,
            "acquisition_source": user_row.acquisition_source,
        }

        balances = []
        for acct in Account.objects.filter(owner_user=user_row).select_related("asset").order_by("account_type", "code")[:40]:
            balances.append({
                "id": str(acct.pk),
                "code": acct.code,
                "name": acct.name,
                "account_type": acct.account_type,
                "asset": acct.asset.slug if acct.asset_id else None,
                "balance": str(acct.balance_cached),
                "status": acct.status,
                "enforce_non_negative": acct.enforce_non_negative,
                "updated_at": acct.balance_updated_at,
            })

        miners = []
        for miner in VirtualMiner.objects.filter(user=user_row).select_related("sku")[:100]:
            miners.append({
                "id": str(miner.pk),
                "name": miner.name,
                "sku_name": miner.sku.name if miner.sku_id else "",
                "status": miner.status,
                "algorithm": miner.algorithm,
                "effective_hashrate_ths": str(miner.effective_hashrate_ths),
                "uptime_pct": str(miner.uptime_pct),
                "started_at": miner.started_at,
                "expires_at": miner.expires_at,
                "is_sandbox": miner.is_sandbox,
            })

        orders = []
        for order in Order.objects.filter(user=user_row).order_by("-created_at")[:50]:
            orders.append({
                "id": str(order.pk),
                "number": getattr(order, "number", "") or str(order.pk)[:8],
                "status": order.status,
                "order_type": getattr(order, "order_type", ""),
                "total_amount": str(getattr(order, "total_amount", "")),
                "currency": getattr(order, "currency", ""),
                "created_at": order.created_at,
            })

        recent_transactions = []
        lines = (
            EntryLine.objects.filter(account__owner_user=user_row)
            .select_related("entry", "account", "asset")
            .order_by("-created_at")[:50]
        )
        for line in lines:
            entry = line.entry
            recent_transactions.append({
                "id": str(line.pk),
                "entry_id": str(entry.pk),
                "entry_type": entry.entry_type,
                "status": entry.status,
                "description": entry.description,
                "amount": str(line.amount),
                "asset": line.asset.slug if line.asset_id else (entry.fx_currency or ""),
                "running_balance_after": str(line.running_balance_after),
                "posted_at": entry.posted_at,
                "created_at": line.created_at,
            })

        deposits = []
        for dep in Deposit.objects.filter(user=user_row).select_related("asset").order_by("-created_at")[:25]:
            deposits.append({
                "id": str(dep.pk),
                "tx_hash": dep.tx_hash,
                "asset": dep.asset.slug if dep.asset_id else "",
                "confirmations": dep.confirmations,
                "confirmations_required": dep.confirmations_required,
                "status": dep.status,
                "requires_review": dep.requires_review,
                "risk_flags": dep.risk_flags,
                "first_seen_at": dep.first_seen_at,
                "credited_at": dep.credited_at,
            })

        withdrawals = []
        for wd in Withdrawal.objects.filter(user=user_row).select_related("asset").order_by("-requested_at")[:25]:
            withdrawals.append({
                "id": str(wd.pk),
                "asset": wd.asset.slug if wd.asset_id else "",
                "amount": str(wd.amount),
                "status": wd.status,
                "destination_address": wd.destination_address,
                "requested_at": wd.requested_at,
                "approved_at": wd.approved_at,
                "confirmed_at": wd.confirmed_at,
                "rejection_reason": wd.rejection_reason,
                "tx_hash": wd.tx_hash,
            })

        kyc_cases = []
        for case in VerificationCase.objects.filter(user=user_row).order_by("-created_at")[:10]:
            kyc_cases.append({
                "id": str(case.pk),
                "tier": case.tier,
                "status": case.status,
                "risk_level": getattr(case, "risk_level", ""),
                "created_at": case.created_at,
                "decided_at": getattr(case, "decided_at", None),
            })

        security_events = []
        for event in SecurityEvent.objects.filter(user=user_row).order_by("-created_at")[:25]:
            security_events.append({
                "id": str(event.pk),
                "event_type": event.event_type,
                "severity": event.severity,
                "description": event.description,
                "ip_address": event.ip_address,
                "resolved": event.resolved,
                "created_at": event.created_at,
            })

        totals = {
            "miner_count": len(miners),
            "active_miners": sum(1 for m in miners if m["status"] == VirtualMinerStatus.ACTIVE),
            "order_count": Order.objects.filter(user=user_row).count(),
            "deposit_count": len(deposits),
            "withdrawal_count": len(withdrawals),
            "open_security_events": SecurityEvent.objects.filter(user=user_row, resolved=False).count(),
        }

        return Response({
            "profile": profile,
            "balances": balances,
            "miners": miners,
            "orders": orders,
            "transactions": recent_transactions,
            "deposits": deposits,
            "withdrawals": withdrawals,
            "kyc_cases": kyc_cases,
            "security_events": security_events,
            "totals": totals,
        })

    def patch(self, request, user_id):'''

src = src.replace(old_head, GET_METHOD, 1)

# ---------------------------------------------------------------- bulk action view
BULK_VIEW = '''class CpanelUsersBulkActionView(CpanelAPIView):
    """Bulk block/unfreeze/suspend with compliance gating and audit trail."""

    permission_classes = (IsStaff,)

    def post(self, request):
        if not (
            request.user.is_superuser
            or request.user.groups.filter(name="compliance").exists()
        ):
            return Response(
                {"error": {"code": "permission_denied", "message": "Compliance role required.", "details": {}}},
                status=403,
            )
        serializer = UserBulkStatusSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        user_ids = [str(uid) for uid in serializer.validated_data["user_ids"]]
        new_status = serializer.validated_data["status"]
        reason = serializer.validated_data["reason"]

        from apps.accounts.services import revoke_all_sessions

        targets = list(User.objects.filter(pk__in=user_ids))
        found_ids = {str(u.pk) for u in targets}
        skipped_self = [uid for uid in user_ids if uid == str(request.user.pk)]
        targets = [u for u in targets if str(u.pk) != str(request.user.pk)]

        updated = []
        for user_row in targets:
            before = {"status": user_row.status}
            user_row.status = new_status
            user_row.save(update_fields=["status", "updated_at"])
            if user_row.status in (UserStatus.SUSPENDED, UserStatus.FROZEN, UserStatus.BANNED):
                revoke_all_sessions(user_row)
            audit(
                request,
                category=StaffActionCategory.ACCOUNT,
                action="user.bulk_status_change",
                target_model="accounts.User",
                target_id=user_row.pk,
                target_user=user_row,
                before=before,
                after={"status": user_row.status},
                reason=reason,
            )
            updated.append({"id": str(user_row.pk), "email": user_row.email, "status": user_row.status})

        return Response({
            "updated": updated,
            "not_found": [uid for uid in user_ids if uid not in found_ids],
            "skipped_self": skipped_self,
        })


'''
anchor2 = "class CpanelMinerSkusView(CpanelAPIView):"
assert src.count(anchor2) == 1
src = src.replace(anchor2, BULK_VIEW + anchor2, 1)

# ---------------------------------------------------------------- imports: json + get_platform_setting
if "\nimport json\n" not in src:
    src = src.replace("from datetime import datetime, time, timedelta",
                      "import json\nfrom datetime import datetime, time, timedelta", 1)
if "get_platform_setting" not in src.split("class ")[0].split("from apps.common.platform_settings import")[1][:200]:
    src = src.replace("from apps.common.platform_settings import invalidate_platform_setting",
                      "from apps.common.platform_settings import get_platform_setting, invalidate_platform_setting", 1)

open(P, 'w').write(src)
print("views patched OK")
