# About CryptoMine

CryptoMine is a **hardware-backed virtual miner rental platform**: customers
rent a slice of hashrate on physical mining hardware that the operator owns
and runs, and receive a pro-rata share of what the fleet actually mines.
Every number shown to a customer — balances, earnings, contracts, deposits
and withdrawals — is derived from posted backend records, never from
simulated inventory or fictional capacity.

## What this project is

- A production-oriented web application pairing a **Django 5.2 / DRF**
  backend with a **React 19 + Vite + TypeScript** frontend.
- An **accrual-accounting ledger**: customer balances are double-entry
  journal lines, so every credit has a matching debit and statements can be
  reconciled line-by-line against the treasury.
- A **physical-fleet marketplace**: listings map one-to-one to real rigs in
  named facilities, with measured hashrate, power consumption and uptime
  instead of invented specs.
- A **guarded money-movement pipeline**: deposits arrive via signed custody
  webhooks and are credited idempotently; withdrawals require two-person
  staff approval before anything reaches custody.

## What this project is *not*

- Not a Ponzi-style yield scheme: there are no guaranteed returns. Earnings
  projections are explicitly labelled as estimates and are computed from each
  unit's own telemetry.
- Not a custodial exchange, broker-dealer or investment product. It does not
  provide financial advice, and operating it may require licenses depending
  on your jurisdiction (see `LICENSE`, section 4).
- Not fully turnkey: live pool/price feeds beyond the built-in providers, and
  some external integrations listed in `.env.example`, are still stubs or
  optional. Simulated telemetry, where present, is visibly tagged as such.

## Architecture at a glance

| Layer      | Technology                                             |
| ---------- | ------------------------------------------------------ |
| Backend    | Python 3.13, Django 5.2, Django REST Framework, Celery |
| Data       | PostgreSQL (production), SQLite (development), Redis   |
| Custody    | Fystack MPC wallets (deposits, withdrawal submission)  |
| Frontend   | React 19, Vite, TypeScript                             |
| Ops        | Docker Compose (app, prod, monitoring), GitHub Actions CI |

Key backend domains (`backend/apps/`): `accounts`, `fleet` (rigs, telemetry,
simulation & ingestion), `miners`, `pricing`, `orders` (marketplace &
contracts), `ledger` (double-entry balances, statements), `accrual` (epoch
settlement), `wallets` (deposits & guarded withdrawals), `kyc`, `backoffice`
(`/cpanel` administration).

## Who maintains it

The project is developed and maintained by **Shiaka Mustapha**. Contributions
are welcome through issues and pull requests; please keep changes consistent
with the invariants documented in `README.md` (posted-ledger-only figures,
two-person withdrawal approval, labelled estimates and simulated data).

## License

CryptoMine is released under a proprietary license with limited evaluation
rights — see [LICENSE](LICENSE) for the exact terms. Commercial or hosted
use requires a separate written agreement.
