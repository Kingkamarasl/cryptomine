// Customer-facing API + shared marketplace/miner APIs.
import express from 'express';
import crypto from 'crypto';
import { db, nowISO, logAudit, notify, getSetting } from '../db.js';
import { sessions, SESSION_COOKIE, requireUser, currentUser, walletSummary, activeCapacity, earningsSummary, uptimeStats, txList, btcSpot } from '../util.js';
import { tickDeposits } from '../seed.js';

export const api = express.Router();

// ---------------- auth (demo: email only, no password) ----------------
api.post('/auth/login', (req, res) => {
  const email = String(req.body.email || '').trim().toLowerCase();
  const user = db.prepare('SELECT * FROM users WHERE lower(email)=?').get(email);
  if (!user) return res.status(401).json({ error: 'No account with that email' });
  if (user.status === 'suspended') return res.status(403).json({ error: 'Account suspended — contact support' });
  const token = crypto.randomBytes(24).toString('hex');
  sessions.set(token, { userId: user.id, createdAt: Date.now(), lastSeen: Date.now() });
  res.setHeader('Set-Cookie', `${SESSION_COOKIE}=${token}; Path=/; HttpOnly; SameSite=Lax`);
  logAudit({ actorUserId: user.id, actor: user.email, action: 'auth.login', entityType: 'user', entityId: user.id, ip: req.ip });
  res.json({ ok: true, user: { id: user.id, name: user.name, email: user.email, role: user.role } });
});

api.post('/auth/logout', (req, res) => {
  const tok = (req.headers.cookie || '').split(';').map(s => s.trim()).find(s => s.startsWith(SESSION_COOKIE + '='));
  if (tok) sessions.delete(tok.split('=')[1]);
  res.setHeader('Set-Cookie', `${SESSION_COOKIE}=; Path=/; HttpOnly; Max-Age=0`);
  res.json({ ok: true });
});

api.get('/auth/me', (req, res) => {
  const u = currentUser(req);
  res.json(u ? { user: { id: u.id, name: u.name, email: u.email, role: u.role, kyc_status: u.kyc_status } } : { user: null });
});

// ---------------- dashboard ----------------
api.get('/dashboard/summary', requireUser, (req, res) => {
  tickDeposits();
  const w = walletSummary(req.user.id);
  const cap = activeCapacity(req.user.id);
  const earn = earningsSummary(req.user.id);
  const up = uptimeStats(req.user.id);
  const contracts = db.prepare(`
    SELECT c.*, r.tag, f.name facility_name, m.manufacturer, m.model, m.nominal_hashrate_ths, m.coin
    FROM contracts c JOIN rigs r ON r.id=c.rig_id JOIN facilities f ON f.id=r.facility_id JOIN miner_models m ON m.id=r.model_id
    WHERE c.user_id=? ORDER BY c.created_at DESC LIMIT 20`).all(req.user.id);
  const recentTx = txList(req.user.id, { limit: 8 });
  const alerts = db.prepare('SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 10').all(req.user.id);
  const unread = db.prepare('SELECT COUNT(*) c FROM notifications WHERE user_id=? AND read_at IS NULL').get(req.user.id).c;
  // per-rig live status for contracted rigs
  const rigStatus = db.prepare(`
    SELECT r.id, r.tag, r.status, m.model, rr.hashrate_ths, rr.temperature_c, rr.read_at, rr.source
    FROM contracts c JOIN rigs r ON r.id=c.rig_id JOIN miner_models m ON m.id=r.model_id
    LEFT JOIN rig_readings rr ON rr.id=(SELECT id FROM rig_readings x WHERE x.rig_id=r.id ORDER BY read_at DESC LIMIT 1)
    WHERE c.user_id=? AND c.status='active'`).all(req.user.id);
  res.json({
    portfolioUsd: w.portfolioUsd, spot: w.spot, wallets: w.wallets,
    capacity: cap, earnings: earn, uptime: up,
    contracts, recentTx, alerts, unread, rigStatus,
    telemetryMode: getSetting('telemetry_mode', 'simulated'),
  });
});

api.get('/dashboard/activity', requireUser, (req, res) => {
  const txs = txList(req.user.id, req.query);
  const audit = db.prepare(`
    SELECT a.* FROM audit_logs a WHERE a.actor_user_id=? ORDER BY a.created_at DESC LIMIT 50`).all(req.user.id);
  res.json({ transactions: txs, accountActivity: audit });
});

api.post('/notifications/read', requireUser, (req, res) => {
  db.prepare("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL").run(nowISO(), req.user.id);
  res.json({ ok: true });
});

// ---------------- marketplace (hardware-backed) ----------------
api.get('/marketplace/listings', (req, res) => {
  const { model, facility, algorithm, minThs, maxPrice, sort } = req.query;
  let sql = `
    SELECT r.id rig_id, r.tag, r.status, r.rental_price_per_day price, r.listed_for_rent,
           f.name facility_name, f.location, f.photo facility_photo,
           m.id model_id, m.slug, m.manufacturer, m.model, m.algorithm, m.nominal_hashrate_ths,
           m.power_watts, m.efficiency_j_per_gh, m.coin, m.photo model_photo, m.description,
           (SELECT AVG(rr.hashrate_ths) FROM rig_readings rr WHERE rr.rig_id=r.id AND rr.read_at>=datetime('now','-24 hour')) measured_ths_24h,
           (SELECT AVG(rr.uptime_pct) FROM rig_readings rr WHERE rr.rig_id=r.id AND rr.read_at>=datetime('now','-30 day')) uptime_30d,
           (SELECT COUNT(*) FROM contracts ct WHERE ct.rig_id=r.id) prior_contracts,
           (SELECT COALESCE(AVG(ct.rate_per_day), r.rental_price_per_day) FROM contracts ct WHERE ct.rig_id=r.id AND ct.status IN ('active','completed')) historical_rate
    FROM rigs r JOIN facilities f ON f.id=r.facility_id JOIN miner_models m ON m.id=r.model_id
    WHERE r.listed_for_rent=1`;
  const params = {};
  if (model) { sql += ' AND m.slug=@model'; params.model = model; }
  if (facility) { sql += ' AND f.id=@facility'; params.facility = facility; }
  if (algorithm) { sql += ' AND m.algorithm=@algorithm'; params.algorithm = algorithm; }
  if (minThs) { sql += ' AND m.nominal_hashrate_ths>=@minThs'; params.minThs = Number(minThs); }
  if (maxPrice) { sql += ' AND r.rental_price_per_day<=@maxPrice'; params.maxPrice = Number(maxPrice); }
  if (sort === 'price_asc') sql += ' ORDER BY r.rental_price_per_day ASC';
  else if (sort === 'price_desc') sql += ' ORDER BY r.rental_price_per_day DESC';
  else if (sort === 'hashrate') sql += ' ORDER BY m.nominal_hashrate_ths DESC';
  else sql += ' ORDER BY measured_ths_24h DESC';
  const listings = db.prepare(sql).all(params);
  const models = db.prepare('SELECT DISTINCT m.* FROM miner_models m JOIN rigs r ON r.model_id=m.id WHERE r.listed_for_rent=1').all();
  const facilities = db.prepare('SELECT * FROM facilities').all();
  res.json({ listings, models, facilities });
});

// Estimate projection helper — clearly flagged as estimate, derived from measured history.
api.get('/marketplace/estimate/:rigId', (req, res) => {
  const rigId = Number(req.params.rigId);
  const rig = db.prepare(`SELECT r.*, m.nominal_hashrate_ths, m.algorithm, m.coin FROM rigs r JOIN miner_models m ON m.id=r.model_id WHERE r.id=?`).get(rigId);
  if (!rig) return res.status(404).json({ error: 'Rig not found' });
  const hist = db.prepare(`
    SELECT AVG(rr.hashrate_ths) avg_hr, AVG(rr.uptime_pct) avg_up, COUNT(*) n
    FROM rig_readings rr WHERE rr.rig_id=? AND rr.read_at>=datetime('now','-7 day')`).get(rigId);
  if (!hist.n) return res.json({ estimate: null, note: 'No measurement history for this unit yet.' });
  const spot = btcSpot();
  const btcPerThPerDay = 0.0000445; // network-derived proxy stored in earnings records
  const effThs = hist.avg_hr * (hist.avg_up / 100);
  const dailyBtc = +(effThs * btcPerThPerDay).toFixed(8);
  const dailyUsd = +(dailyBtc * spot).toFixed(2);
  const powerKwhDay = (rig.power_watts * 24) / 1000;
  res.json({
    labelled_as_estimate: true,
    basis: `${hist.n} telemetry samples over trailing 7 days (source recorded per sample)`,
    days: [30, 60, 90, 180, 365].map(d => ({
      days: d,
      projected_btc: +(dailyBtc * d).toFixed(8),
      projected_usd: +(dailyUsd * d).toFixed(2),
      est_power_kwh: +(powerKwhDay * d).toFixed(1),
    })),
    disclaimer: 'Projections extrapolate this unit’s own measured hashrate and uptime at the current network difficulty and BTC price of $' + spot.toLocaleString() + '. Mining output varies with difficulty and price; this is not a guarantee.',
  });
});

api.get('/marketplace/detail/:rigId', (req, res) => {
  const rigId = Number(req.params.rigId);
  const rig = db.prepare(`
    SELECT r.*, f.name facility_name, f.location, f.country, f.power_source, f.photo facility_photo, f.avg_pue,
           m.slug, m.manufacturer, m.model, m.algorithm, m.nominal_hashrate_ths, m.hashrate_tolerance_pct,
           m.power_watts spec_power_watts, m.efficiency_j_per_gh, m.coin, m.release_year, m.photo model_photo, m.description
    FROM rigs r JOIN facilities f ON f.id=r.facility_id JOIN miner_models m ON m.id=r.model_id WHERE r.id=?`).get(rigId);
  if (!rig) return res.status(404).json({ error: 'Rig not found' });
  const latest = db.prepare('SELECT * FROM rig_readings WHERE rig_id=? ORDER BY read_at DESC LIMIT 1').get(rigId);
  const perf = db.prepare(`
    SELECT substr(read_at,1,10) d, AVG(hashrate_ths) hr, AVG(uptime_pct) up, AVG(temperature_c) t, AVG(power_watts) pw
    FROM rig_readings WHERE rig_id=? AND read_at>=datetime('now','-30 day') GROUP BY d ORDER BY d`).all(rigId);
  const events = db.prepare('SELECT * FROM rig_events WHERE rig_id=? ORDER BY occurred_at DESC LIMIT 20').all(rigId);
  const history = db.prepare(`
    SELECT ct.id, ct.start_date, ct.end_date, ct.duration_days, ct.rate_per_day, ct.total_value, ct.status, u.name renter
    FROM contracts ct JOIN users u ON u.id=ct.user_id WHERE ct.rig_id=? ORDER BY ct.start_date DESC`).all(rigId);
  res.json({ rig, latest, perf, events, history, telemetryMode: getSetting('telemetry_mode', 'simulated') });
});

// Purchase flow: creates contract + debit transaction atomically. Requires KYC verified.
api.post('/marketplace/rent', requireUser, (req, res) => {
  const { rigId, durationDays } = req.body;
  const rig = db.prepare('SELECT r.*, m.coin FROM rigs r JOIN miner_models m ON m.id=r.model_id WHERE r.id=?').get(Number(rigId));
  if (!rig || !rig.listed_for_rent) return res.status(404).json({ error: 'Listing not available' });
  if (rig.status !== 'mining') return res.status(409).json({ error: 'Unit is not currently mining and cannot be rented' });
  const booked = db.prepare(`SELECT 1 x FROM contracts WHERE rig_id=? AND status IN ('pending','active') AND date('now') BETWEEN start_date AND end_date`).get(rig.id);
  if (booked) return res.status(409).json({ error: 'This physical unit is already booked for the requested window' });
  if (req.user.kyc_status !== 'verified') return res.status(403).json({ error: 'KYC verification required before renting hardware' });
  const dur = [30, 60, 90, 180, 365].includes(Number(durationDays)) ? Number(durationDays) : null;
  if (!dur) return res.status(400).json({ error: 'Duration must be one of 30/60/90/180/365 days' });
  const usdWallet = db.prepare(`SELECT * FROM wallets WHERE user_id=? AND currency='USD'`).get(req.user.id);
  const total = +(rig.rental_price_per_day * dur).toFixed(2);
  if (usdWallet.balance < total) return res.status(400).json({ error: `Insufficient USD balance (${total.toFixed(2)} required)` });
  const start = nowISO().slice(0, 10);
  const end = new Date(Date.parse(start) + dur * 86400e3).toISOString().slice(0, 10);

  const tx = db.transaction(() => {
    db.prepare('UPDATE wallets SET balance=ROUND(balance-?,2) WHERE id=?').run(total, usdWallet.id);
    const cid = db.prepare(`INSERT INTO contracts(user_id,rig_id,start_date,end_date,duration_days,rate_per_day,total_value,paid,status,created_at)
                            VALUES(?,?,?,?,?,?,?,?, 'active', ?)`).run(req.user.id, rig.id, start, end, dur, rig.rental_price_per_day, total, total, nowISO()).lastInsertRowid;
    db.prepare(`INSERT INTO transactions(user_id,wallet_id,type,direction,currency,amount,status,reference,note,created_at,settled_at)
                VALUES(?,?, 'rental_charge','debit','USD',?, 'completed', ?, ?, ?, ?)`)
      .run(req.user.id, usdWallet.id, total, `RNT-${cid}`, `Hashrate rental: ${rig.tag} for ${dur} days`, nowISO(), nowISO());
    return cid;
  });
  const cid = tx();
  notify(req.user.id, { kind: 'info', title: 'Rental confirmed', body: `Contract #${cid}: ${rig.tag} secured for ${dur} days.`, link: '/wallet.html' });
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'marketplace.rent', entityType: 'contract', entityId: cid, detail: `rig=${rig.tag} days=${dur} total=${total}`, ip: req.ip });
  res.json({ ok: true, contractId: cid, total });
});

// ---------------- miner detail (professional telemetry view) ----------------
api.get('/miners/:id/telemetry', (req, res) => {
  const rigId = Number(req.params.id);
  const rig = db.prepare('SELECT r.*, m.nominal_hashrate_ths, m.power_watts, m.algorithm FROM rigs r JOIN miner_models m ON m.id=r.model_id WHERE r.id=?').get(rigId);
  if (!rig) return res.status(404).json({ error: 'Not found' });
  const range = ['1h', '24h', '7d'].includes(req.query.range) ? req.query.range : '24h';
  const since = range === '1h' ? "datetime('now','-1 hour')" : range === '24h' ? "datetime('now','-24 hour')" : "datetime('now','-7 day')";
  const series = db.prepare(`SELECT read_at, hashrate_ths, temperature_c, fan_speed_pct, power_watts, pool_connected, rejected_share_pct, uptime_pct, source
                             FROM rig_readings WHERE rig_id=? AND read_at>=${since} ORDER BY read_at`).all(rigId);
  const latest = series.length ? series[series.length - 1] : null;
  const agg = db.prepare(`SELECT AVG(hashrate_ths) avg_hr, MAX(temperature_c) max_t, AVG(power_watts) avg_pw, AVG(uptime_pct) avg_up, SUM(pool_connected)*1.0/COUNT(*) conn_ratio FROM rig_readings WHERE rig_id=? AND read_at>=${since}`).get(rigId);
  res.json({
    rig: { id: rig.id, tag: rig.tag, status: rig.status, pool_name: rig.pool_name, pool_url: rig.pool_url, firmware: rig.firmware, nominal: rig.nominal_hashrate_ths },
    latest, series,
    aggregate: {
      avgHashrate: +(agg.avg_hr || 0).toFixed(2), maxTemp: agg.max_t, avgPower: Math.round(agg.avg_pw || 0),
      avgUptime: +(agg.avg_up || 0).toFixed(2), poolConnRatio: +((agg.conn_ratio || 0) * 100).toFixed(1),
    },
    simulated: series.some(s => s.source === 'simulated'),
    sources: [...new Set(series.map(s => s.source))],
  });
});

api.get('/miners/:id/earnings', (req, res) => {
  const rows = db.prepare(`
    SELECT e.date, e.coin, e.amount_coin, e.btc_value, e.usd_value, e.rate_btc_usd
    FROM earnings e WHERE e.rig_id=? ORDER BY e.date DESC LIMIT 90`).all(Number(req.params.id));
  res.json(rows);
});

api.get('/miners/:id/events', (req, res) => {
  const rows = db.prepare('SELECT * FROM rig_events WHERE rig_id=? ORDER BY occurred_at DESC').all(Number(req.params.id));
  res.json(rows);
});

// ---------------- wallet & earnings ----------------
api.get('/wallet/overview', requireUser, (req, res) => {
  tickDeposits();
  const w = walletSummary(req.user.id);
  const deposits = txList(req.user.id, { type: 'deposit', limit: 50 });
  const withdrawals = txList(req.user.id, { type: 'withdrawal', limit: 50 });
  const earningsByContract = db.prepare(`
    SELECT c.id, r.tag, m.model, MIN(e.date) first_day, MAX(e.date) last_day,
           SUM(e.btc_value) btc, SUM(e.usd_value) usd
    FROM contracts c JOIN earnings e ON e.contract_id=c.id JOIN rigs r ON r.id=c.rig_id JOIN miner_models m ON m.id=r.model_id
    WHERE e.user_id=? GROUP BY c.id ORDER BY last_day DESC`).all(req.user.id);
  res.json({ ...w, deposits, withdrawals, earningsByContract, settings: {
    withdrawal_min_usd: Number(getSetting('withdrawal_min_usd', 50)),
    withdrawal_fee_pct: Number(getSetting('withdrawal_fee_pct', 2)),
    deposit_min_usd: Number(getSetting('deposit_min_usd', 20)),
  }});
});

api.post('/wallet/deposit', requireUser, (req, res) => {
  const amount = Number(req.body.amount);
  if (!(amount >= Number(getSetting('deposit_min_usd', 20)))) return res.status(400).json({ error: 'Minimum deposit is ' + getSetting('deposit_min_usd', 20) + ' USD' });
  const wallet = db.prepare(`SELECT * FROM wallets WHERE user_id=? AND currency='USD'`).get(req.user.id);
  const reqConf = Number(getSetting('btc_required_confirmations', 3));
  const info = db.prepare(`INSERT INTO transactions(user_id,wallet_id,type,direction,currency,amount,status,confirmations,required_confirmations,address,reference,note,created_at)
                           VALUES(?,?, 'deposit','credit','USD',?, 'pending', 0, ?, 'bc1qdemo' || lower(hex(randomblob(18))), 'DEP-'||upper(hex(randomblob(4))), 'On-chain deposit awaiting confirmations', ?)`);
  const id = info.run(req.user.id, wallet.id, +amount.toFixed(2), reqConf, nowISO()).lastInsertRowid;
  db.prepare('UPDATE wallets SET pending_deposits=ROUND(pending_deposits+?,2) WHERE id=?').run(amount, wallet.id);
  notify(req.user.id, { kind: 'transaction', title: 'Deposit initiated', body: `Deposit #${id} of $${amount.toFixed(2)} awaiting ${reqConf} confirmations.` });
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'wallet.deposit', entityType: 'transaction', entityId: id, detail: `$${amount}`, ip: req.ip });
  res.json({ ok: true, id });
});

api.post('/wallet/withdraw', requireUser, (req, res) => {
  const amount = Number(req.body.amount);
  const currency = ['USD', 'BTC'].includes(req.body.currency) ? req.body.currency : 'USD';
  const address = String(req.body.address || '').trim();
  if (!address) return res.status(400).json({ error: 'Destination address required' });
  if (req.user.kyc_status !== 'verified') return res.status(403).json({ error: 'KYC verification required for withdrawals' });
  const min = Number(getSetting('withdrawal_min_usd', 50));
  if (!(amount >= (currency === 'USD' ? min : 0.0001))) return res.status(400).json({ error: 'Below minimum withdrawal' });
  const wallet = db.prepare('SELECT * FROM wallets WHERE user_id=? AND currency=?').get(req.user.id, currency);
  const feePct = Number(getSetting('withdrawal_fee_pct', 2));
  const fee = currency === 'USD' ? +(amount * feePct / 100).toFixed(2) : +(amount * feePct / 100).toFixed(8);
  if (!wallet || wallet.balance < amount + fee) return res.status(400).json({ error: 'Insufficient balance including fee' });
  const id = db.prepare(`INSERT INTO transactions(user_id,wallet_id,type,direction,currency,amount,status,address,reference,note,created_at)
                         VALUES(?,?, 'withdrawal','debit',?, ?, 'processing', ?, ?, ?, ?)`)
    .run(req.user.id, wallet.id, currency, amount, address, 'WD-' + crypto.randomBytes(4).toString('hex').toUpperCase(),
      `Fee ${fee} ${currency} (${feePct}%) — queued for admin approval`, nowISO()).lastInsertRowid;
  db.prepare('UPDATE wallets SET balance=ROUND(balance-?,8) WHERE id=?').run(amount + fee, wallet.id);
  notify(req.user.id, { kind: 'transaction', severity: 'info', title: 'Withdrawal requested', body: `Withdrawal #${id} submitted for review.` });
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'wallet.withdraw', entityType: 'transaction', entityId: id, detail: `${amount} ${currency}`, ip: req.ip });
  res.json({ ok: true, id, fee });
});

api.get('/wallet/statement.csv', requireUser, (req, res) => {
  const from = req.query.from, to = req.query.to;
  const rows = txList(req.user.id, { from, to, limit: 100000 });
  const esc = v => `"${String(v ?? '').replace(/"/g, '""')}"`;
  const header = 'id,type,direction,currency,amount,status,reference,tx_hash,address,created_at,settled_at,note';
  const csv = [header, ...rows.map(t => [t.id, t.type, t.direction, t.currency, t.amount, t.status, esc(t.reference), t.tx_hash, t.address, t.created_at, t.settled_at, esc(t.note)].join(','))].join('\n');
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'wallet.statement_download', entityType: 'statement', detail: `from=${from || ''} to=${to || ''} rows=${rows.length}` });
  res.setHeader('Content-Type', 'text/csv');
  res.setHeader('Content-Disposition', `attachment; filename="cryptomine-statement-${req.user.id}.csv"`);
  res.send(csv);
});

api.get('/wallet/reconciliation', requireUser, (req, res) => {
  const ledgers = db.prepare(`
    SELECT date, coin, SUM(amount_coin) amt, SUM(btc_value) btc, SUM(usd_value) usd
    FROM earnings WHERE user_id=? GROUP BY date, coin ORDER BY date DESC LIMIT 120`).all(req.user.id);
  const payouts = db.prepare(`
    SELECT created_at, amount, reference, status FROM transactions WHERE user_id=? AND type='mining_earning' ORDER BY created_at DESC LIMIT 120`).all(req.user.id);
  // match payout transactions to earning-day aggregates by rounded value
  const matched = payouts.map(p => {
    const e = ledgers.find(l => Math.abs(l.btc - p.amount) < 1e-9);
    return { ...p, matched_ledger_date: e ? e.date : null, state: e ? 'matched' : 'unmatched' };
  });
  res.json({ ledgers, payouts: matched, unmatched: matched.filter(m => m.state === 'unmatched').length });
});
