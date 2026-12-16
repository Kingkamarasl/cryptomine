# Backups

Two things must be backed up, and they fail differently:

| Data | Loss means | How |
|---|---|---|
| PostgreSQL | Lost balances, unreconcilable ledger | `./backup.sh` (pg_dump, checksummed, retained) |
| Media volume (KYC documents) | AMLR/GDPR record-keeping breach | `./backup.sh` (tar of the volume) |
| Secrets (`.env`, keys) | Custody access loss | Operator secret store — **never** in this repo |

## Running it

```bash
# From the repo root, on the production host:
BACKUP_DIR=/var/backups/cryptomine ./infra/backup/backup.sh
```

Schedule it with the host scheduler, e.g. cron at 03:15 UTC:

```cron
15 3 * * * cd /srv/cryptomine && BACKUP_DIR=/var/backups/cryptomine ./infra/backup/backup.sh >> /var/log/cryptomine-backup.log 2>&1
```

Then **copy the directory off the host** (object storage, another machine).
A backup on the same disk as the database is not a backup.

## Proving it works

```bash
./infra/backup/restore-drill.sh            # restores the newest dump into a scratch DB
./infra/backup/restore-drill.sh path.dump  # or a specific one
```

The drill restores into a throwaway database, checks the ledger tables, and
drops it. Run it after any schema change and at least monthly. Track the date
of the last drill somewhere operators can see it.

## Restoring for real

Only with the stack stopped and a decision recorded:

```bash
docker compose -f docker-compose.prod.yml stop api worker beat web
docker compose -f docker-compose.prod.yml up -d db
docker compose -f docker-compose.prod.yml exec -T db \
  psql -U cryptomine -d postgres -c 'DROP DATABASE cryptomine' -c 'CREATE DATABASE cryptomine'
docker compose -f docker-compose.prod.yml exec -T db \
  pg_restore -U cryptomine -d cryptomine --no-owner < /var/backups/cryptomine/<dump>
docker compose -f docker-compose.prod.yml up -d
```

After restoring, run the reconciliation task and compare ledger balances with
custody before accepting deposits again.
