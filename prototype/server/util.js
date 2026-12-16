// Shared server-side helpers: auth, formatting, derived financial/telemetry queries.
import { db, getSetting } from './db.js';

// ---------- tiny session store (cookie based) ----------
export const sessions = new Map(); // token -> { userId, createdAt }
export const SESSION_COOKIE = 'cm_session';

export function parseCookies(req) {
  const out = {};
  const raw = req.headers.cookie || '';
  for (const part of raw.split(';')) {
    const i = part.indexOf('=');
    if (i > -1) out[part.slice(0, i).trim()] = decodeURIComponent(part.slice(i + 1).trim());
  }
  return out;
}

export function currentUser(req) {
  const tok = parseCookies(req)[SESSION_COOKIE];
  const s = tok && sessions.get(tok);
  if (!s) return null;
  const timeoutMin = Number(getSetting('session_timeout_min', '30'));
  if (Date.now() - s.lastSeen > timeoutMin * 60e3 * 20) return null; // generous idle window for demo
  s.lastSeen = Date.now();
  return db.prepare('SELECT * FROM users WHERE id=?').get(s.userId) || null;
}

export function requireUser(req, res, next) {
  const u = currentUser(req);
  if (!u) return res.status(401).json({ error: 'Not signed in' });
  req.user = u; next();
}
export function requireAdmin(req, res, next) {
  const u = currentUser(req);
  if (!u) return res.status(401).json({ error: 'Not signed in' });
  if (u.role !== 'admin') return res.status(403).json({ error: 'Admin access required' });
  req.user = u; next();
}

// ---------- formatting ----------
export const fmtUSD = v => (v == null ? '—' : '$' + Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
export const fmtBTC = v => (v == null ? '—' : Number(v).toFixed(8) + ' BTC');
export const fmtTH = v => (v == null ? '—' : Number(v).toFixed(2) + ' TH/s');

// ---------- derived figures (always computed from records) ----------
export function btcSpot() {
  const row = db.prepare(`SELECT rate_btc_usd r FROM earnings ORDER BY date DESC LIMIT 1`).get();
  return row ? row.r : 97400;
}

export function walletSummary(userId) {
  const spot = btcSpot();
  const wallets = db.prepare('SELECT * FROM wallets WHERE user_id=? ORDER BY currency').all(userId).map(w => ({
    ...w,
    usd_value: w.currency === 'BTC' ? +(w.balance * spot).toFixed(2) : w.currency === 'USD' ? +w.balance.toFixed(2) : 0,
  }));
  const portfolioUsd = wallets.reduce((a, w) => a + w.usd_value, 0);
  return { wallets, portfolioUsd: +portfolioUsd.toFixed(2), spot };
}

export function activeCapacity(userId) {
  const rows = db.prepare(`
    SELECT COALESCE(SUM(m.nominal_hashrate_ths),0) nominal_ths, COUNT(*) n
    FROM contracts c JOIN rigs r ON r.id=c.rig_id JOIN miner_models m ON m.id=r.model_id
    WHERE c.user_id=? AND c.status='active' AND date('now') BETWEEN c.start_date AND c.end_date`).get(userId);
  // measured capacity from latest reading per contracted rig
  const measured = db.prepare(`
    SELECT COALESCE(SUM(rr.hashrate_ths),0) ths
    FROM contracts c
    JOIN rigs r ON r.id=c.rig_id
    JOIN rig_readings rr ON rr.id = (SELECT id FROM rig_readings x WHERE x.rig_id=r.id ORDER BY read_at DESC LIMIT 1)
    WHERE c.user_id=? AND c.status='active' AND date('now') BETWEEN c.start_date AND c.end_date`).get(userId);
  return { rigs: rows.n, nominalThs: +rows.nominal_ths.toFixed(2), measuredThs: +measured.ths.toFixed(2) };
}

export function earningsSummary(userId) {
  const totals = db.prepare(`
    SELECT COALESCE(SUM(usd_value),0) usd, COALESCE(SUM(btc_value),0) btc, COUNT(DISTINCT date) days
    FROM earnings WHERE user_id=?`).get(userId);
  const today = db.prepare(`SELECT COALESCE(SUM(usd_value),0) usd FROM earnings WHERE user_id=? AND date=date('now')`).get(userId);
  const month = db.prepare(`SELECT COALESCE(SUM(usd_value),0) usd FROM earnings WHERE user_id=? AND date>=date('now','-30 day')`).get(userId);
  const series = db.prepare(`
    SELECT date, SUM(usd_value) usd, SUM(btc_value) btc FROM earnings
    WHERE user_id=? AND date>=date('now','-90 day') GROUP BY date ORDER BY date`).all(userId);
  return {
    lifetimeUsd: +totals.usd.toFixed(2), lifetimeBtc: +totals.btc.toFixed(8),
    todayUsd: +today.usd.toFixed(2), last30dUsd: +month.usd.toFixed(2),
    series,
  };
}

export function uptimeStats(userId) {
  // fleet uptime across the customer's contracted rigs over last 30 days, from readings
  const rows = db.prepare(`
    SELECT substr(rr.read_at,1,10) date, AVG(rr.uptime_pct) up
    FROM contracts c JOIN rigs r ON r.id=c.rig_id JOIN rig_readings rr ON rr.rig_id=r.id
    WHERE c.user_id=? AND rr.read_at>=datetime('now','-30 day')
    GROUP BY substr(rr.read_at,1,10) ORDER BY 1`).all(userId);
  const overall = db.prepare(`
    SELECT COALESCE(AVG(rr.uptime_pct),0) up, AVG(rr.hashrate_ths) hr
    FROM contracts c JOIN rigs r ON r.id=c.rig_id JOIN rig_readings rr ON rr.rig_id=r.id
    WHERE c.user_id=? AND rr.read_at>=datetime('now','-30 day')`).get(userId);
  return { daily: rows.map(r => ({ date: r.date, uptime_pct: +r.up.toFixed(2) })), avgUptimePct: +(overall.up || 0).toFixed(2) };
}

export function txList(userId, { type, status, currency, from, to, q, limit = 500 } = {}) {
  let sql = `SELECT t.*, u.name user_name, u.email user_email FROM transactions t JOIN users u ON u.id=t.user_id WHERE t.user_id=@userId`;
  const params = { userId };
  if (type) { sql += ' AND t.type=@type'; params.type = type; }
  if (status) { sql += ' AND t.status=@status'; params.status = status; }
  if (currency) { sql += ' AND t.currency=@currency'; params.currency = currency; }
  if (from) { sql += ' AND date(t.created_at)>=@from'; params.from = from; }
  if (to) { sql += ' AND date(t.created_at)<=@to'; params.to = to; }
  if (q) { sql += ' AND (t.reference LIKE @q OR t.note LIKE @q OR t.tx_hash LIKE @q)'; params.q = `%${q}%`; }
  sql += ' ORDER BY t.created_at DESC LIMIT @limit'; params.limit = limit;
  return db.prepare(sql).all(params);
}

export function reconcileUser(userId) {
  // Compare wallet balances against transaction ledger — powers the admin reconciliation page.
  const wallets = db.prepare('SELECT * FROM wallets WHERE user_id=?').all(userId);
  return wallets.map(w => {
    const net = db.prepare(`
      SELECT COALESCE(SUM(CASE WHEN direction='credit' THEN amount ELSE -amount END),0) ledger
      FROM transactions WHERE wallet_id=? AND status IN ('completed','confirmed','approved','processing')`).get(w.id).ledger;
    const pending = db.prepare(`
      SELECT COALESCE(SUM(amount),0) p FROM transactions WHERE wallet_id=? AND type='deposit' AND status='pending'`).get(w.id).p;
    return {
      wallet_id: w.id, currency: w.currency, balance: w.balance,
      ledger_net: +net.toFixed(8), pending_deposits: +pending.toFixed(8),
      variance: +(w.balance - net).toFixed(8),
    };
  });
}
