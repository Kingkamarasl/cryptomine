"""End-to-end smoke test against a running dev server.

Exercises the milestone-2 flows over real HTTP: legal versions -> register ->
login -> me -> onboarding -> KYC submit -> KYC status. Run with the venv python
while `manage.py runserver` is up on 127.0.0.1:8000.
"""
import sys
import time

import httpx

BASE = "http://127.0.0.1:8000"
EMAIL = f"smoke-{int(time.time())}@example.com"
PASSWORD = "a-strong-smoke-password-42"

failures: list[str] = []


def check(label: str, response: httpx.Response, expected: int) -> dict:
    ok = response.status_code == expected
    marker = "PASS" if ok else "FAIL"
    print(f"[{marker}] {label}: {response.status_code} (expected {expected})")
    if not ok:
        print(f"       body: {response.text[:400]}")
        failures.append(label)
        return {}
    try:
        return response.json()
    except Exception:
        return {}


with httpx.Client(base_url=BASE, timeout=30.0) as client:
    check("healthz", client.get("/healthz"), 200)
    check("readyz", client.get("/readyz"), 200)
    meta = check("public meta", client.get("/api/v1/meta/"), 200)
    legal = check("legal versions (public)", client.get("/api/v1/auth/legal-versions/"), 200)

    tos = legal.get("tos_version", "2026.1")
    privacy = legal.get("privacy_version", "2026.1")
    print(f"       tos={tos} privacy={privacy} jurisdiction={meta.get('platform', {}).get('jurisdiction')}")

    registered = check(
        "register",
        client.post(
            "/api/v1/auth/register/",
            json={
                "email": EMAIL,
                "password": PASSWORD,
                "password_confirm": PASSWORD,
                "country_of_residence": "IE",
                "tos_version": tos,
                "privacy_version": privacy,
            },
        ),
        201,
    )
    print(f"       tier={registered.get('kyc_tier')} exploring={registered.get('is_exploring')} status={registered.get('status')}")

    check("duplicate register is rejected", client.post(
        "/api/v1/auth/register/",
        json={
            "email": EMAIL,
            "password": PASSWORD,
            "password_confirm": PASSWORD,
            "tos_version": tos,
            "privacy_version": privacy,
        },
    ), 400)

    check("login with wrong password -> 401", client.post(
        "/api/v1/auth/login/", json={"email": EMAIL, "password": "not-the-password"}
    ), 401)

    check("login for unknown account -> same 401", client.post(
        "/api/v1/auth/login/", json={"email": "nobody-here@example.com", "password": "not-the-password"}
    ), 401)

    login = check("login", client.post("/api/v1/auth/login/", json={"email": EMAIL, "password": PASSWORD}), 200)
    if not client.cookies.get("cryptomine_access"):
        print("FATAL: no access cookie; cannot continue authenticated checks")
        sys.exit(1)

    me = check("me", client.get("/api/v1/auth/me/"), 200)
    print(f"       can_rent={me.get('can_rent')} can_withdraw={me.get('can_withdraw')} next_tier={me.get('next_tier_requirements', {}).get('missing')}")

    csrf_token = client.cookies.get("csrftoken")
    if csrf_token:
        client.headers["X-CSRFToken"] = csrf_token

    check("onboarding state", client.get("/api/v1/auth/onboarding/"), 200)

    with httpx.Client(base_url=BASE, timeout=30.0) as anonymous:
        check("me is 401 without a session cookie", anonymous.get("/api/v1/auth/me/"), 401)

    submitted = check(
        "submit KYC case (tier 2)",
        client.post(
            "/api/v1/kyc/cases/submit/",
            json={
                "tier": 2,
                "legal_name": "Smoke Test",
                "date_of_birth": "1990-01-02",
                "nationality": "IE",
                "country_of_residence": "IE",
                "address_line1": "1 Smoke Street",
                "city": "Dublin",
                "postcode": "D01 XYZ",
            },
        ),
        200,
    )
    print(f"       case={submitted.get('id')} status={submitted.get('status')} review_due={submitted.get('review_due_at')}")

    status_body = check("kyc status", client.get("/api/v1/kyc/status/"), 200)
    print(
        f"       tier={status_body.get('tier')} active_case={bool(status_body.get('active_case'))} "
        f"retention_years={status_body.get('retention_years')} can_withdraw={status_body.get('can_withdraw')}"
    )

    check("kyc consents", client.get("/api/v1/kyc/consents/"), 200)

    check("withdraw marketing consent", client.post("/api/v1/kyc/consents/marketing/withdraw/"), 200)
    check(
        "AML consent withdrawal is refused",
        client.post("/api/v1/kyc/consents/aml_monitoring/withdraw/"),
        409,
    )

    check("OpenAPI schema", client.get("/api/schema/"), 200)

print()
if failures:
    print(f"SMOKE FAILED: {len(failures)} check(s): {', '.join(failures)}")
    sys.exit(1)
print("SMOKE OK - all checks passed")
