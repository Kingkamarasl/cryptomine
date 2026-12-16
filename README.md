<h1 align="center">CryptoMine</h1>

<p align="center">
  <a href="#quickstart"><img src="https://img.shields.io/badge/Django-5.2-092E20?logo=django&logoColor=white" alt="Django 5.2"></a>
  <a href="#quickstart"><img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white" alt="Python 3.13"></a>
  <a href="#frontend"><img src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black" alt="React 19"></a>
  <a href="#frontend"><img src="https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white" alt="TypeScript"></a>
  <a href="https://github.com/Kingkamarasl/cryptomine/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/Kingkamarasl/cryptomine/ci.yml?branch=master&label=CI&logo=githubactions&logoColor=white" alt="CI status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Proprietary-red" alt="License: Proprietary"></a>
  <a href="ABOUT.md"><img src="https://img.shields.io/badge/About-CryptoMine-blueviolet" alt="About"></a>
  <a href="#the-five-invariants"><img src="https://img.shields.io/badge/Ledger-Double--entry-yellowgreen" alt="Double-entry ledger"></a>
  <a href="#compliance-global-operation-eu-home-jurisdiction"><img src="https://img.shields.io/badge/KYC-Amber%20Group-orange" alt="KYC / AML posture"></a>
</p>

Virtual miner rental platform. Customers rent a slice of **hashrate on hardware
the operator owns and operates**, upgrade it with hardware modules, and receive a
pro-rata share of what the fleet actually mines.

> New here? Read [ABOUT.md](ABOUT.md) for what this project is (and is not),
> and [LICENSE](LICENSE) before using the code — redistribution and commercial
> use are restricted.

Django 5.2 (Python 3.13) + DRF backend, React 19 + Vite + TypeScript frontend,
Fystack for MPC custody, PostgreSQL and Redis in production.

**Current state: hardware-backed miner rental, accrual settlement and guarded
withdrawals are live.** The full customer ledger is posted, not simulated:
`GET /api/v1/ledger/balances/` and `GET /api/v1/ledger/statement/` derive
balances and history from posted journal lines, the public asset catalogue is at
`GET /api/v1/pricing/assets/`, deposit addresses provision a Fystack Hyper wallet
on first request, and `GET /api/v1/wallets/deposits/` shows the deposit pipeline.
Confirmed deposits arrive by Ed25519-signed webhook and are credited through an
idempotent double-entry posting, so a redelivered callback cannot credit twice.
The marketplace and order APIs rent contracts on ASIC, GPU and CPU hardware
profiles. Epoch settlement posts pro-rata accruals into the same ledger. Staff
create and edit SKUs and provision customer contracts in `/cpanel`; customers
model realised-projection earnings at `/calculator`.

`POST /api/v1/wallets/withdrawals/` holds the customer's funds against a
`platform:withdrawal-payable` liability and captures travel-rule data, but it
**does not submit to custody**. Every request enters `pending_approval`. A staff
reviewer inspects deposits, balances, mining accruals and KYC in `/cpanel`, then
a second, different staff member approves and submits. Only then does the
idempotent `request-withdrawal` reach Fystack; status webhooks settle the hold
against treasury on broadcast and reverse it in full on failure or cancellation.

Rig telemetry now has a simulated physics engine (`apps.fleet.tasks.simulate_rig`,
running every 30 seconds on the fleet queue): eco/normal/turbo profiles, fan
curves, thermal derating and shutdown, share rolls and energy accumulation,
modelled on the Antminer X9 simulator. Staff drive it from the **Rigs** tab in
`/cpanel` (operating modes, fan control, thermal limits, fault
injection/clearance, all audited), and customers see live telemetry on the
miner-detail page. Real ingestion now exists alongside the simulator
(`docs/ingestion.md`): signed-pool payout webhooks, generic pool-API polling
and mempool.space payout-address watching create idempotent `PoolPayout`
rows (the only source of distributable rewards), and rigs report real
telemetry via signed agent push or a polled `collector_url` — real samples
take precedence over simulation automatically. Live pool/price feeds beyond
these providers and the external credentials in `.env.example` are still
not built.

---

## Quickstart

```bash
# Backend (SQLite by default - no Docker needed)
cd backend
python -m venv .venv && .venv\Scripts\activate      # Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
python manage.py migrate
python manage.py createsuperuser                    # for /django-admin/ only
python manage.py runserver                          # http://localhost:8000
pytest                                              # full suite

# Frontend
cd frontend
npm install
npm run dev                                         # http://localhost:5173 (proxies /api to :8000)
npm run build                                       # type-check + production build
```

End-to-end smoke test over real HTTP, with `runserver` already up:

```bash
cd backend && .venv\Scripts\python.exe scripts\smoke_e2e.py
```

It walks register → duplicate-register → login → wrong-password login →
unknown-account login → me → onboarding → KYC case submit → KYC status →
consent withdrawal → AML-consent refusal, and fails loudly on any mismatch.

Full stack with PostgreSQL, Redis, Celery worker and beat:

```bash
copy .env.example .env      # then fill in real values
docker compose up --build
```

Useful URLs: `/api/docs/` (Swagger), `/api/schema/` (OpenAPI), `/django-admin/`
(the operational surface for milestone 1 — KYC review queue, withdrawal
approval, fleet and epoch management).

Configuration lives in `.env` at the repo root, read by Django, Celery and
docker-compose alike. `.env` is gitignored; `.env.example` documents every key.

---

## Architecture

```
backend/
  config/            settings (base/dev/prod/test), celery, urls, env loading
  apps/
    common/          base models, money fields, validators, error envelope, middleware
    pricing/         asset catalogue, price quotes
    accounts/        custom user, verification tiers, auth audit, GDPR erasure
    ledger/          double-entry books  <- everything financial goes through here
    kyc/             CDD cases, documents, liveness, sanctions, review trail
    wallets/         Fystack custody, deposits, withdrawals, travel rule
    fleet/           facilities, rigs, pools, telemetry, real pool payouts
    miners/          SKUs, upgradeable hardware modules, virtual miner instances
    orders/          rentals, upgrades, renewals, promotions
    accrual/         epoch settlement, pro-rata distribution, shortfalls
    backoffice/      runtime platform settings, staff action audit, announcements
frontend/
  src/lib/           api client, types, formatters, sandbox + catalogue data
  src/components/    layout shell, UI primitives, earnings chart
  src/pages/         landing, register, login, onboarding, dashboard, marketplace,
                     SKU detail, my miners, miner detail, wallet, earnings, verify
  src/stores/        auth/session (zustand)
```

Import direction is one-way; cross-app foreign keys are declared as string
references so module load order never matters:

```
common -> pricing -> accounts -> ledger -> kyc -> wallets
                                             -> fleet -> miners -> orders -> accrual
backoffice reads from all of the above
```

---

## The five invariants

These are enforced in the database, not merely in application code, because a
task that crashes mid-run or a webhook that redelivers must not be able to break
them.

| # | Invariant | Enforcement |
|---|---|---|
| 1 | A journal entry nets to zero **per asset** | `JournalEntry.assert_balanced()` in `post()`, inside a transaction |
| 2 | A customer balance can never go negative | `Account.enforce_non_negative` + DB `CHECK non_negative_balance_when_enforced` |
| 3 | A deposit can never be credited twice | `Deposit.idempotency_key` unique, `uniq_deposit_txout` on (tx_hash, tx_index, asset) |
| 4 | The platform can never distribute more than it mined | DB `CHECK epoch_never_over_distributes` and `pool_never_over_distributes` |
| 5 | A biometric template is never stored | DB `CHECK never_store_biometric_template` |

Each has a test in `apps/ledger/tests.py`, `apps/accrual/tests.py` or
`apps/kyc/tests.py`.

**Balances are derived, never authoritative.** `Account.balance_cached` is a
performance field; the truth is `SUM(EntryLine.amount)` for that account and
asset. `Account.refresh_balance()` recomputes it and the reconciliation task
alerts on drift. Posted entries are immutable — corrections are reversing
entries, never edits, so the books can be reproduced as they stood on any date.

Sign convention: line amounts are **debit-positive**. A customer's custodial
balance is a `LIABILITY` account with a **credit** normal balance, because funds
held for a customer are funds owed to them. `balance_cached` is stored in the
account's normal direction, so a customer sees a positive number. Getting this
backwards is the classic route to a negative balance that becomes a solvency
problem.

---

## Economics: where the yield comes from

You chose **self-operated fleet**, so the accrual model is built around that and
nothing else.

Per epoch (default 24h), for each algorithm:

```
gross        = sum of PoolPayout rows received in the window
distributable = gross - pool fee - metered electricity - other costs - platform fee
user_share   = (miner effective TH/s x seconds active) / sum over all miners
user_net     = distributable x user_share
```

`MinerSku.reward_mode` selects the behaviour:

- **`pro_rata_actual`** (default, and the only recommended mode) — users receive
  their share of what was actually mined. Earnings vary with difficulty, uptime,
  pool luck and price. Nothing is promised.
- **`fixed_rate`** — a declared daily amount per TH/s. This creates an
  unconditional liability. It is gated behind `ACCRUAL_ENFORCE_NO_OVERSELL` and
  writes a `ShortfallEvent` whenever the fleet cannot fund it.

**The shortfall is the honesty mechanism.** When the fleet underperforms,
`ShortfallEvent` records expected vs. actual, the cause, how many customers were
affected, how it was resolved, and whether they were told. It cannot be deleted.
The alternative — quietly funding the gap from incoming deposits — is precisely
the mechanism that turns a hardware-backed business into a Ponzi, so the schema
makes that path loud instead of easy.

**Capacity is measured, not assumed.** `FleetCapacitySnapshot` records total,
sellable and sold hashrate over time, and `MINING.MAX_CAPACITY_UTILISATION`
(default 0.90) caps how much can be sold. Hardware upgrades increase a miner's
`effective_hashrate_ths`, which feeds back into sold capacity — an upgrade is not
a free multiplier, it consumes real fleet headroom and adds real power draw to
the electricity deduction.

There is **no field anywhere in the schema for a guaranteed return**. Projected
earnings live in `RewardProjection`, are derived from realised epoch history, and
carry an observed min/max range plus a confidence level. The UI renders the range
alongside the estimate, never a bare number.

### Hardware classes are modelled on real equipment

Every SKU carries an explicit `hardware_class` (`asic`, `gpu` or `cpu`), a
`reference_hardware` string and free-form `specs`. The catalogue UI and the
customer's miner pages show the reference model, manufacturer, cooling, noise
class and indicative real-world performance next to the contracted hashrate. The
class comparison on `/marketplace` cites current and previous-generation models —
for example Antminer S21, Whatsminer M60S, an 8× RTX 4090 rig and an EPYC 7742
node — and links to [NiceHash mining hardware](https://www.nicehash.com/mining-hardware)
as an external reference point.

The figures are **illustrative class characteristics compiled from manufacturer
specifications**, not live availability, a hashrate guarantee or a yield promise.
Firmware, overclock, ambient temperature, algorithm and uptime move real numbers
substantially. `specs` also records the indicative power/efficiency figures used
to explain the class; the platform's virtual capacity unit remains the contracted
hashrate on the order.

`python manage.py seed_catalog` previews the ASIC/GPU/CPU sample SKUs and only
writes with `--apply`, because catalogue rows control what customers can rent and
at what price.

### Catalogue and contract administration

Staff manage the catalogue and the resulting customer contracts in `/cpanel` →
**Miners**. ASIC, GPU and CPU SKUs can be created or edited with hardware
identity, performance, commercial terms, availability and specs; provisioning a
contract copies the SKU figures onto a `VirtualMiner` and records a
`MinerEvent`. Every mutation requires a reason, staff MFA and writes a
`StaffAction` row. Editing a SKU deliberately does **not** rewrite existing
contracts — changing a miner's SKU requires terminating and re-provisioning, so
the customer history and the audit trail stay truthful.

---

## Compliance: global operation, EU home jurisdiction

CryptoMine onboards customers **worldwide** — registration and KYC accept any
ISO 3166-1 country (the canonical 249-code list lives in
`apps/common/countries.py` and is published via `/meta/`; the validator
accepts exactly that set). Residency in comprehensively sanctioned
jurisdictions (default `RESTRICTED_COUNTRIES`: BY, CU, IR, KP, RU, SY,
operator-overridable) is refused at registration. Contracts remain priced and
settled in EUR everywhere. The operator's home jurisdiction and MiCA CASP
authorisation (pending) are EU-facing; local law may restrict availability in
specific countries, which is an operator policy decision layered on top of
the sanctions default.

| Requirement | Where it lives |
|---|---|
| MiCA CASP authorisation | `COMPLIANCE` settings, published via `/meta/` and the site footer |
| Risk-based CDD, periodic review | `VerificationCase`, `KycRefreshPolicy` (36/24/12 months by risk) |
| PEP handling | `VerificationCase.is_pep` + senior sign-off required for approval |
| Sanctions screening, repeated | `SanctionsScreen` (one row per run, with list version) |
| AMLR travel rule ≥ €1,000 | `TravelRuleRecord`, written **before** broadcast, retained independently |
| AMLR 5-year CDD retention | `IdentityDocument.retention_until` / `legal_hold` |
| GDPR Art. 17 erasure | `ErasureRequest` with granted/refused categories and recorded legal basis |
| GDPR Art. 9 biometric data | `LivenessCheck` stores the match result only; template storage is DB-blocked |
| Ongoing monitoring evidence | `LoginEvent`, `SecurityEvent`, `StaffAction`, `CustodyApiCall` |
| Runtime-adjustable controls | `TierLimit` and `PlatformSetting` (dual-authorisation option) |

**The retention conflict is modelled explicitly rather than resolved silently.**
GDPR erasure and the AMLR five-year duty genuinely conflict for identity
documents. `IdentityDocument.is_erasure_eligible` returns False while a legal
hold applies, and an `ErasureRequest` can be `partially_granted` with
`legal_hold_reasons` recording the statutory basis. Erasure is granted for
everything deletable and refused in writing for everything that is not. Purging
is a separate, evidenced act (`purged_at`, `purge_method`,
`purge_evidence_ref`) — never a cascade delete, and admin deletion of CDD records
is disabled outright.

**Tier 0 is the explore tier.** No email, no deposit, no identity data, no
ability to move money — the dashboard runs on a sandbox balance in its own
ledger namespace (`sandbox:<user>:<asset>`) that is never commingled with
custodial accounts. This satisfies both the product requirement (browse before
committing) and data minimisation (collect nothing until there is a reason).

---

## Fystack integration

Verified against `docs.fystack.io` before the schema was designed.

| Concern | Fystack |
|---|---|
| Base URL | `https://api.fystack.io/api/v1` |
| Auth | workspace `apiKey` + `apiSecret` |
| Per-user wallet | `POST /wallets` `{wallet_type: "standard", wallet_purpose: "user", sweep_task_id}` |
| Deposit address | `GET /wallets/:id/deposit-address?asset_id=&address_type=` |
| Balances | `GET /wallets/:id/balances` |
| Withdrawal request | `POST /wallets/:id/request-withdrawal` + `X-Idempotency-Key` |
| Withdrawal status | `GET /wallets/:id/withdrawals/:withdrawal_id` |
| Treasury consolidation | `sweep_task_id` on wallet creation |
| Gas | `gas_sponsorship_enabled` |
| Webhooks | Ed25519 over canonicalized JSON, `x-webhook-signature` (hex) |

`standard` (Hyper) wallets are used per customer: HD-derived instantly from the
workspace master seed, which is cheap enough to provision on the first
deposit-address request. `wallet_purpose: "user"` hides them from the Fystack
dashboard so the operator's portal stays readable.

**Chain coverage is EVM, Solana, Tron and Bitcoin only.** The seeded asset
catalogue respects this — USDT exists as two rows (`usdt-evm`, `usdt-tron`)
because they have different confirmation counts, different fees and are not
fungible without a bridge. Account codes use the asset **slug**, never the
symbol, so those two balances can never collide.

Implemented in `apps/wallets`: HMAC request signing, retry with backoff on
transient failures, a `CustodyApiCall` audit row for every attempt, lazy wallet
provisioning, idempotent deposit-address creation, Ed25519 webhook verification,
idempotent deposit crediting, and the two-phase withdrawal flow. `WebhookEvent`
persists raw payloads with a `signature_valid` flag, because a missing deposit
cannot be diagnosed after the fact without them.

A withdrawal request debits the customer and credits
`platform:withdrawal-payable:<asset>`, so the funds are visibly held while the
coins are still in custody. The request then stops at `pending_approval`; no
provider call is made. The `/cpanel` inspection view assembles the evidence a
reviewer needs before approving: account balances, credited deposits, posted
mining accruals, combined EUR coverage of the requested value, KYC tier, travel
rule, destination address age/whitelist state and the recorded risk flags.

Two different staff members must approve. The first approval records the reviewer
and keeps the row pending; the same person cannot also provide the second
approval (`second_approver_required`, enforced in the service and by a database
constraint). The second approval submits the withdrawal. The Fystack withdrawal
UUID is the `X-Idempotency-Key` on every retry, which makes an ambiguous timeout
safe to resend. On `withdrawal.executed` the payable is settled against treasury;
on `withdrawal.failed` or `withdrawal.cancelled` the hold (and settlement, if one
was posted) is reversed and the customer's balance restored. Amount or recipient
mismatches hold settlement and mark the row for manual review instead of paying
blindly.

---

## Frontend

React 19 + Vite 8 + TypeScript + Tailwind v4, TanStack Query for server state,
zustand for the session. Dark-first design system defined as CSS custom
properties in `src/index.css`; `npm run build` type-checks and bundles clean.

The **explore-mode path is the default call to action** on the landing page.
Clicking it enters a guest session with no network call and no data collected,
and renders the real dashboard layout with simulated figures. A persistent
banner marks every figure as simulated, and the wallet's withdraw tab is
replaced with an explanation rather than a disabled control.

Onboarding is a four-step wizard where **every step is skippable and states what
skipping costs**: contact verification unlocks deposits and renting, identity
unlocks withdrawals, and the deposit is never a precondition for anything except
having funds.

Live endpoints today: `GET /api/v1/meta/` (tier ladder, compliance thresholds,
epoch length) and `POST /api/v1/auth/token/`. Everything else renders from
`src/lib/sandbox.ts` and `src/lib/catalog.ts`, which are shaped to match the
milestone-2 responses so only the data source changes when the API lands.

The customer earnings calculator at `/calculator` is the forward-looking
surface. **My rented devices** scales each contract's latest realised projection
by its effective hashrate; **Model a contract** scales a public projection by
quantity, term and planned uptime. Both show the observed min/max range,
confidence, epoch window and the explicit non-guarantee disclosure. A SKU with
no realised projection shows “Projection unavailable” rather than an invented
number.

Chart accessibility: the earnings palette was validated with the dataviz checker,
which flagged the green/blue pair as close under deuteranopia and tritanopia
simulation. Each series therefore also carries a distinct dash pattern, is named
in the key, and is repeated as exact figures — hue is never the only encoding.
Units, window length and sample size are stated in the caption.

### Security posture and URL design

Detail URLs carry opaque UUIDs (`/marketplace/<uuid>`, `/miners/<uuid>`, and
`<uuid:pk>` converters on every API detail route). The SPA validates the UUID
format before any fetch — malformed params render not-found with zero API
calls — and the UUID is an identifier, never a credential: miner detail is
owner-scoped server-side (anonymous 401, other customers 404), and the public
accrual trace no longer embeds miner UUIDs. Static segments (`/cpanel`,
`/dashboard`) are deliberately not randomised: route strings ship in the JS
bundle and leak through logs/history, so obscurity is not a control —
authorisation is. Secrets never travel in URLs: password-reset links use the
URL fragment and the page scrubs the address bar immediately.

Session hardening: the React Query cache is wiped on every login/logout/
explore transition (no cross-account bleed on shared browsers), only
non-sensitive hints are persisted (the profile is re-fetched from
`/auth/me/`), authenticated and staff routes wait for session restore behind
router guards, password change/reset blacklist every outstanding token,
suspended/frozen accounts are rejected at authentication and refresh, and
deposit/order tier limits are enforced in services (tier-0 deposit cap,
rent/upgrade gates, module constraints). Order fulfilment is atomic and
term-correct (one ACTIVE miner per unit, module installs recompute effective
hashrate/power, renewals extend the term). OpenAPI/Swagger are staff-only
outside DEBUG, production sourcemaps are off, and `seed_e2e.py` hard-refuses
non-local DEBUG databases.

Still to finish before real money (see the audit recommendations): wire the
marketplace checkout UI to the order APIs, real rig telemetry collectors
(simulated physics now fills `RigTelemetry` until then) and pool/price ingestion
with dead-feed alarms, a sanctions-screening vendor gate and truthful KYC
storage attestation, Fernet key rotation (MultiFernet), Alertmanager
receivers, scheduled orphan tasks, a working PlatformSettings kill-switch,
customer announcements, backups/PITR with a restore drill, a verified Docker
compose boot (incl. WhiteNoise admin static and TLS termination), and
startup enforcement of production secrets (no console email/SMS, no
placeholder keys). The working-tree `.env` also needs owner-only ACLs, and
its local secrets rotated if the tree ever leaves this machine.

---

## Testing

```bash
cd backend && pytest -q
```

The concentration is deliberate — they target the invariants that
cannot be repaired after the fact:

- **`apps/ledger/tests.py`** — balanced posting, sign convention on
  credit-normal accounts, imbalance rejection (including cross-asset),
  overdraft refusal, exact-balance withdrawal, idempotency on both journal
  entries and deposit txouts, reversal immutability, frozen accounts, seeded
  platform accounts.
- **`apps/accrual/tests.py`** — the over-distribution ceiling, per-pool ceiling,
  one accrual per miner per epoch, shortfall recording, epoch ordering.
- **`apps/kyc/tests.py`** — legal hold blocks erasure, unheld-and-expired is
  erasable, partial-grant recording, biometric template prohibition, review
  trail ordering, `PROTECT` against cascade deletion, risk-based refresh
  intervals.
- **`apps/accounts/tests.py`** — email normalisation (including the admin path
  that bypasses the manager), case-insensitive uniqueness, tier gating for
  rent/withdraw, withdrawal lock, asset uniqueness per chain, address
  validators including burn-address rejection.
- **`apps/wallets/test_fystack.py`** — request canonicalisation, the exact body
  that is signed and sent, retry behaviour and audit rows.
- **`apps/wallets/test_webhooks.py`** — signature rejection without persistence,
  replay deduplication, pending → confirmed transitions, amount-mismatch holds,
  minimum-credit rejection and exactly-once ledger crediting.
- **`apps/wallets/test_withdrawals.py`** — hold posting and payable accounting,
  idempotent and conflicting replays, address cooldown, tier and travel-rule
  gates, ambiguous-timeout retention, provider rejection reversal, mandatory
  first and second approvals, same-approver refusal, funding-evidence inspection,
  and executed → confirmed / failed / cancelled webhook transitions including
  settlement reversal.
- **`apps/miners/tests.py`** — SKU hardware identity on customer miner and public
  detail responses (`hardware_class`, reference model, specs) without leaking the
  owner.
- **`apps/ledger/test_api.py`**, **`apps/pricing/test_api.py`** — customer
  isolation, lazy account creation, public asset catalogue shape.
- **`apps/backoffice/test_api.py`** — staff-only control-panel access, senior
  EDD approval, document review, role changes, audited announcements,
  ASIC/GPU/CPU catalogue CRUD, efficiency derivation, contract provisioning and
  updates, and expiry/field-immutability guards.
- **`apps/wallets/test_reconciliation.py`** — provider balance snapshots, sweep
  inference, ledger drift repair, custody variance and deposit recovery.
- **`apps/common/test_checks.py`**, **`apps/common/test_health.py`** —
  production PostgreSQL/Redis/secrets configuration checks and health/metrics.
- **Playwright (`frontend/tests/e2e`)** — registration/login cookie session,
  reload restore, logout clearing, MFA login challenge, staff MFA enrolment,
  KYC document review, hardware-class comparison and miner hardware identity,
  announcement creation, and withdrawal inspection through first approval in a
  real browser.

`ruff check` is clean. `manage.py check` passes. `manage.py check --deploy`
reports the missing production configuration as warnings under dev settings
and errors under non-debug settings; HSTS, SSL redirect and secure cookies are
all set in `config/settings/prod.py`.

---

## Production deployment and monitoring

Production uses `config.settings.prod`, PostgreSQL, Redis, Gunicorn, Celery
worker/beat and an Nginx-served frontend build:

```bash
cp .env.example .env   # fill real secrets; never commit .env
cd backend && python manage.py check_production
docker compose -f docker-compose.prod.yml up -d --build
```

The API exposes `/healthz` for liveness, `/readyz` for database readiness and
`/readyz?deep=1` for database plus cache readiness. `/metrics` emits
Prometheus counters/gauges for users, miners, KYC, withdrawals, unswept
deposits, failed webhooks and custody API failures. In production it requires
`METRICS_TOKEN` as either `Authorization: Bearer <token>` or `X-Metrics-Token`.

Optional monitoring:

```bash
mkdir -p secrets
printf 'Bearer %s' "$METRICS_TOKEN" > secrets/metrics_token
docker compose -f docker-compose.prod.yml -f docker-compose.monitoring.yml \
  --profile monitoring up -d prometheus grafana
```

Set `LOG_FORMAT=json` for container log collectors and optionally set
`SENTRY_DSN` in production for Django exception reporting. Browser end-to-end
tests run with `cd frontend && npm run test:e2e`; Playwright starts the local
Django/Vite stacks and seeds deterministic staff/customer fixtures.

---

## Decisions worth reviewing before launch

1. **`reward_mode` default.** `pro_rata_actual` is the default and
   `fixed_rate` is available but flagged. If you intend to advertise a rate,
   that is a `fixed_rate` SKU and it creates an unfunded liability the moment
   the fleet underperforms — worth an explicit decision now.
2. **Jurisdiction of incorporation.** `COMPLIANCE_HOME_JURISDICTION=IE` is a
   placeholder. MiCA CASP authorisation is a substantial process, and operating
   before it is granted is a live regulatory risk in the EU. This needs a legal
   answer, not an engineering one.
3. **Manual KYC throughput.** The review queue is fully built in the Django
   admin. It will not scale past low hundreds of cases per day — a vendor
   (Sumsub/Veriff/Persona) should be wired behind the same `VerificationCase`
   states before launch.
4. **Token storage.** JWTs are held only in httpOnly cookies with a readable
   CSRF cookie/header pair for unsafe browser requests. The Authorization
   header remains available to non-browser API clients.
5. **Field-level encryption.** `EncryptedCharField` now uses Fernet. Real KYC
   data still requires a production key from a secrets manager/KMS and a key
   rotation plan; the deterministic development key must never be reused.
6. **Media storage.** KYC uploads go to local `MEDIA_ROOT` in dev. Production
   needs encrypted object storage with access logging, and `/media/` must never
   be publicly routable.
7. **Bundle size.** Route-level code splitting keeps the initial bundle much
   smaller than the chart bundle. Continue budgeting lazy chart/control-panel
   chunks as features grow.

## Not yet built / external configuration required

The accrual settlement, earnings/projection rebuilds, fleet telemetry/capacity,
optional price refresh, miner expiry, stale-order cancellation and reconciliation
tasks are implemented and scheduled. Provider credentials and operational choices
still required before real funds: a configured `PRICE_FEED_URL`, production
SMS/email backends, firmware-specific rig adapters beyond the generic
poll/push collectors, real pool credentials for the generic-API provider,
Fystack keys/webhook verification + sweep/treasury configuration, encrypted
private KYC object storage, KMS-backed field-encryption keys, jurisdiction/MiCA
authorisation, and alert notification routing for Prometheus/Grafana.


## License & further reading

- [ABOUT.md](ABOUT.md) — project purpose, scope, architecture summary and maintainer.
- [LICENSE](LICENSE) — proprietary license: evaluation and contribution use is
  permitted; redistribution and any commercial or hosted use require a separate
  written agreement.
