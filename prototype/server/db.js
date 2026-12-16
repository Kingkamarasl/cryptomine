// CryptoMine — database layer (SQLite via better-sqlite3)
import Database from 'better-sqlite3';
import path from 'path';
import fs from 'fs';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const dataDir = path.join(__dirname, '..', 'data');
if (!fs.existsSync(dataDir)) fs.mkdirSync(dataDir, { recursive: true });

export const DB_PATH = process.env.CRYPTOMINE_DB || path.join(dataDir, 'cryptomine.db');
export const db = new Database(DB_PATH);
db.pragma('journal_mode = WAL');
db.pragma('foreign_keys = ON');

export function migrate() {
  db.exec(`
  CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'customer' CHECK (role IN ('customer','admin')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','closed')),
    kyc_status TEXT NOT NULL DEFAULT 'unverified' CHECK (kyc_status IN ('unverified','pending','verified','rejected')),
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS wallets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    currency TEXT NOT NULL,              -- USD | BTC | ETH
    balance REAL NOT NULL DEFAULT 0,     -- confirmed available balance
    pending_deposits REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    wallet_id INTEGER REFERENCES wallets(id),
    type TEXT NOT NULL CHECK (type IN ('deposit','withdrawal','mining_earning','rental_charge','rental_income','fee','adjustment')),
    direction TEXT NOT NULL CHECK (direction IN ('credit','debit')),
    currency TEXT NOT NULL,
    amount REAL NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','confirmed','processing','approved','rejected','completed','failed')),
    confirmations INTEGER NOT NULL DEFAULT 0,
    required_confirmations INTEGER NOT NULL DEFAULT 0,
    tx_hash TEXT,
    address TEXT,
    reference TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    settled_at TEXT
  );

  CREATE TABLE IF NOT EXISTS facilities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    location TEXT NOT NULL,
    country TEXT NOT NULL,
    power_source TEXT NOT NULL,
    contracted_power_kw REAL NOT NULL,
    avg_pue REAL NOT NULL DEFAULT 1.08,
    photo TEXT,
    status TEXT NOT NULL DEFAULT 'operational' CHECK (status IN ('operational','maintenance','offline'))
  );

  CREATE TABLE IF NOT EXISTS miner_models (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    manufacturer TEXT NOT NULL,
    model TEXT NOT NULL,
    algorithm TEXT NOT NULL,
    nominal_hashrate_ths REAL NOT NULL,      -- TH/s spec
    hashrate_tolerance_pct REAL NOT NULL DEFAULT 5,
    power_watts REAL NOT NULL,               -- wall power at stock
    efficiency_j_per_gh REAL NOT NULL,       -- J/TH
    coin TEXT NOT NULL,                      -- primary mined coin
    release_year INTEGER NOT NULL,
    photo TEXT,
    description TEXT
  );

  CREATE TABLE IF NOT EXISTS rigs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag TEXT UNIQUE NOT NULL,                -- physical asset id e.g. RIG-YYB-014
    facility_id INTEGER NOT NULL REFERENCES facilities(id),
    model_id INTEGER NOT NULL REFERENCES miner_models(id),
    serial TEXT UNIQUE NOT NULL,
    purchase_date TEXT NOT NULL,
    pool_url TEXT NOT NULL,
    pool_name TEXT NOT NULL,
    firmware TEXT NOT NULL,
    ip_address TEXT NOT NULL,
    rack_position TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('mining','idle','maintenance','fault','offline')) DEFAULT 'mining',
    listed_for_rent INTEGER NOT NULL DEFAULT 0,
    rental_price_per_day REAL,               -- customer price per day for full-unit rental
    commissioning_note TEXT
  );

  CREATE TABLE IF NOT EXISTS rig_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rig_id INTEGER NOT NULL REFERENCES rigs(id),
    read_at TEXT NOT NULL,
    hashrate_ths REAL NOT NULL,
    temperature_c REAL NOT NULL,             -- hotspot temp
    fan_speed_pct REAL NOT NULL,
    power_watts REAL NOT NULL,
    uptime_pct REAL NOT NULL,
    pool_connected INTEGER NOT NULL,         -- 0/1
    rejected_share_pct REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'simulated' CHECK (source IN ('collector','manual','simulated'))
  );
  CREATE INDEX IF NOT EXISTS idx_readings_rig_time ON rig_readings(rig_id, read_at);

  CREATE TABLE IF NOT EXISTS rig_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rig_id INTEGER NOT NULL REFERENCES rigs(id),
    occurred_at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('maintenance','fault','repair','firmware','power','note')),
    severity TEXT NOT NULL DEFAULT 'info' CHECK (severity IN ('info','warning','critical')),
    title TEXT NOT NULL,
    detail TEXT,
    resolved_at TEXT,
    technician TEXT
  );

  CREATE TABLE IF NOT EXISTS contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    rig_id INTEGER NOT NULL REFERENCES rigs(id),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    duration_days INTEGER NOT NULL,
    rate_per_day REAL NOT NULL,
    total_value REAL NOT NULL,
    paid REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('pending','active','completed','cancelled')) DEFAULT 'pending',
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS earnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    contract_id INTEGER REFERENCES contracts(id),
    rig_id INTEGER REFERENCES rigs(id),
    date TEXT NOT NULL,
    coin TEXT NOT NULL,
    amount_coin REAL NOT NULL,
    btc_value REAL NOT NULL,
    usd_value REAL NOT NULL,
    rate_btc_usd REAL NOT NULL,
    credited INTEGER NOT NULL DEFAULT 0
  );
  CREATE INDEX IF NOT EXISTS idx_earnings_user_date ON earnings(user_id, date);

  CREATE TABLE IF NOT EXISTS kyc_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    document_type TEXT NOT NULL,
    document_ref TEXT NOT NULL,
    country TEXT NOT NULL,
    submitted_at TEXT NOT NULL,
    reviewed_at TEXT,
    reviewer TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
    risk_level TEXT NOT NULL DEFAULT 'low' CHECK (risk_level IN ('low','medium','high')),
    notes TEXT
  );

  CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER REFERENCES users(id),
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT,
    detail TEXT,
    ip TEXT,
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL,           -- alert | info | transaction | system
    severity TEXT NOT NULL DEFAULT 'info',
    title TEXT NOT NULL,
    body TEXT,
    link TEXT,
    read_at TEXT,
    created_at TEXT NOT NULL
  );
  `);
}

export function nowISO() { return new Date().toISOString(); }
export function daysAgoISO(n) { const d = new Date(); d.setDate(d.getDate() - n); return d.toISOString(); }
export function hoursAgoISO(h) { return new Date(Date.now() - h * 3600e3).toISOString(); }
export function minutesAgoISO(m) { return new Date(Date.now() - m * 60e3).toISOString(); }
export function dateStr(daysBack) { return daysAgoISO(daysBack).slice(0, 10); }

export function getSetting(key, fallback = null) {
  const row = db.prepare('SELECT value FROM settings WHERE key=?').get(key);
  return row ? row.value : fallback;
}
export function setSetting(key, value) {
  db.prepare(`INSERT INTO settings(key,value,updated_at) VALUES(?,?,?)
              ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at`)
    .run(key, String(value), nowISO());
}

export function logAudit({ actorUserId = null, actor, action, entityType, entityId = null, detail = null, ip = null }) {
  db.prepare(`INSERT INTO audit_logs(actor_user_id,actor,action,entity_type,entity_id,detail,ip,created_at)
              VALUES(?,?,?,?,?,?,?,?)`)
    .run(actorUserId, actor, action, entityType, entityId == null ? null : String(entityId), detail, ip, nowISO());
}

export function notify(userId, { kind = 'info', severity = 'info', title, body = null, link = null }) {
  db.prepare(`INSERT INTO notifications(user_id,kind,severity,title,body,link,created_at) VALUES(?,?,?,?,?,?,?)`)
    .run(userId, kind, severity, title, body, link, nowISO());
}
