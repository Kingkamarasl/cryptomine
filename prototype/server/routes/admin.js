// /cpanel administration API — overview, customers, facilities & rigs, marketplace inventory,
// deposits/withdrawals, reconciliation, KYC, configuration, security & audit logs.
import express from 'express';
import { db, nowISO, logAudit, notify, setSetting, getSetting } from '../db.js';
import { requireAdmin, reconcileUser, btcSpot } from '../util.js';
import { recalcPrices } from '../seed.js';

export const admin = express.Router();
admin.use(requireAdmin);

const num = v => (v === '' || v == null ? null : Number(v));

// ---------------- overview & analytics ----------------
admin.get('/overview', (req, res) => {
  const spot = btcSpot();
  const kpis = {
    customers: db.prepare(`SELECT COUNT(*) c FROM users WHERE role='customer'`).get().c,
    activeContracts: db.prepare(`SELECT COUNT(*) c FROM contracts WHERE status='active' AND date('now') BETWEEN start_date AND end_date`).get().c,
    fleetRigs: db.prepare('SELECT COUNT(*) c FROM rigs').get().c,
    miningRigs: db.prepare(`SELECT COUNT(*) c FROM rigs WHERE status='mining'`).get().c,
    listedRigs: db.prepare(`SELECT COUNT(*) c FROM rigs WHERE listed_for_rent=1 AND status='mining'`).get().c,
    fleetHashrateThs: +(db.prepare(`
      SELECT COALESCE(SUM(rr.hashrate_ths),0) s FROM rigs r
      JOIN rig_readings rr ON rr.id=(SELECT id FROM rig_readings x WHERE x.rig_id=r.id ORDER BY read_at DESC LIMIT 1)
      WHERE r.status='mining'`).get().s).toFixed(1),
    revenueLifetimeUsd: +db.prepare(`SELECT COALESCE(SUM(total_value),0) s FROM contracts WHERE status IN ('active','completed')`).get().s.toFixed(2),
    revenue30dUsd: +db.prepare(`SELECT COALESCE(SUM(total_value),0) s FROM contracts WHERE status IN ('active','completed') AND created_at>=datetime('now','-30 day')`).get().s.toFixed(2),
    minedBtc30d: +db.prepare(`SELECT COALESCE(SUM(btc_value),0) s FROM earnings WHERE date>=date('now','-30 day')`).get().s.toFixed(6),
    pendingWithdrawals: db.prepare(`SELECT COUNT(*) c FROM transactions WHERE type='withdrawal' AND status IN ('processing','approved')`).get().c,
    pendingKyc: db.prepare(`SELECT COUNT(*) c FROM kyc_records WHERE status='pending'`).get().c,
    pendingDeposits: db.prepare(`SELECT COUNT(*) c FROM transactions WHERE type='deposit' AND status='pending'`).get().c,
    btcSpot: spot,
  };
  const revenueSeries = db.prepare(`
    SELECT substr(created_at,1,10) d, SUM(amount) usd FROM transactions
    WHERE type='rental_charge' AND created_at>=datetime('now','-90 day') GROUP BY d ORDER BY d`).all();
  const minedSeries = db.prepare(`
    SELECT date d, SUM(usd_value) usd, SUM(btc_value) btc FROM earnings WHERE date>=date('now','-90 day') GROUP BY d ORDER BY d`).all();
  const facilityRows = db.prepare(`
    SELECT f.id, f.name, f.location, f.contracted_power_kw,
           COUNT(r.id) rigs,
           SUM(CASE WHEN r.status='mining' THEN 1 ELSE 0 END) mining,
           COALESCE(SUM(m.nominal_hashrate_ths),0) nominal_ths
    FROM facilities f LEFT JOIN rigs r ON r.facility_id=f.id LEFT JOIN miner_models m ON m.id=r.model_id
    GROUP BY f.id`).all();
  const powerDraw = db.prepare(`
    SELECT COALESCE(SUM(rr.power_watts),0)/1000 kw FROM rigs r
    JOIN rig_readings rr ON rr.id=(SELECT id FROM rig_readings x WHERE x.rig_id=r.id ORDER BY read_at DESC LIMIT 1)`).get().kw;
  res.json({ kpis, revenueSeries, minedSeries, facilityRows, powerDrawKw: +powerDraw.toFixed(1) });
});

// ---------------- customers & accounts ----------------
admin.get('/customers', (req, res) => {
  const { q, role, status, kyc, sort = 'created_desc' } = req.query;
  let sql = `
    SELECT u.*, 
      (SELECT COALESCE(SUM(w.balance * CASE w.currency WHEN 'BTC' THEN ? ELSE 1 END),0) FROM wallets w WHERE w.user_id=u.id) portfolio_usd,
      (SELECT COUNT(*) FROM contracts c WHERE c.user_id=u.id) contracts,
      (SELECT COUNT(*) FROM transactions t WHERE t.user_id=u.id) txns
    FROM users u WHERE 1=1`;
  const params = [btcSpot()];
  if (q) { sql += ' AND (u.name LIKE @q OR u.email LIKE @q)'; params.q = `%${q}%`; }
  if (role) { sql += ' AND u.role=@role'; params.role = role; }
  if (status) { sql += ' AND u.status=@status'; params.status = status; }
  if (kyc) { sql += ' AND u.kyc_status=@kyc'; params.kyc = kyc; }
  sql += { created_desc: ' ORDER BY u.created_at DESC', created_asc: ' ORDER BY u.created_at ASC', name: ' ORDER BY u.name', value: ' ORDER BY portfolio_usd DESC' }[sort] || ' ORDER BY u.created_at DESC';
  res.json(db.prepare(sql).all(params));
});

admin.get('/customers/:id', (req, res) => {
  const id = Number(req.params.id);
  const user = db.prepare('SELECT * FROM users WHERE id=?').get(id);
  if (!user) return res.status(404).json({ error: 'Not found' });
  const wallets = db.prepare('SELECT * FROM wallets WHERE user_id=?').all(id);
  const contracts = db.prepare(`
    SELECT c.*, r.tag, m.model FROM contracts c JOIN rigs r ON r.id=c.rig_id JOIN miner_models m ON m.id=r.model_id WHERE c.user_id=? ORDER BY c.created_at DESC`).all(id);
  const txns = db.prepare('SELECT * FROM transactions WHERE user_id=? ORDER BY created_at DESC LIMIT 100').all(id);
  const kyc = db.prepare('SELECT * FROM kyc_records WHERE user_id=? ORDER BY submitted_at DESC').all(id);
  const notes = db.prepare('SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 20').all(id);
  res.json({ user, wallets, contracts, txns, kyc, notes, reconciliation: reconcileUser(id) });
});

function bulkIds(req) {
  const ids = Array.isArray(req.body.ids) ? req.body.ids.map(Number).filter(Boolean) : [];
  if (!ids.length) throw { status: 400, message: 'No records selected' };
  return ids;
}

admin.post('/customers/bulk/status', (req, res) => {
  const ids = bulkIds(req);
  const { status } = req.body;
  if (!['active', 'suspended', 'closed'].includes(status)) return res.status(400).json({ error: 'Bad status' });
  const stmt = db.prepare('UPDATE users SET status=? WHERE id=? AND role=\'customer\'');
  const tx = db.transaction(() => ids.forEach(i => stmt.run(status, i)));
  tx();
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: `customers.bulk.${status}`, entityType: 'user', entityId: ids.join(','), detail: `${ids.length} accounts`, ip: req.ip });
  res.json({ ok: true, affected: ids.length });
});

admin.post('/customers/bulk/notify', (req, res) => {
  const ids = bulkIds(req);
  const title = String(req.body.title || '').slice(0, 120);
  const body = String(req.body.body || '').slice(0, 500);
  if (!title) return res.status(400).json({ error: 'Title required' });
  const tx = db.transaction(() => ids.forEach(i => notify(i, { kind: 'system', severity: 'info', title, body })));
  tx();
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'customers.bulk.notify', entityType: 'user', entityId: ids.join(','), detail: title, ip: req.ip });
  res.json({ ok: true, sent: ids.length });
});

admin.post('/customers/:id/kyc', (req, res) => {
  const id = Number(req.params.id);
  const { document_type = 'passport', document_ref = 'DOC-' + Date.now(), country = '—', risk_level = 'low', notes = '' } = req.body;
  const kid = db.prepare(`INSERT INTO kyc_records(user_id,document_type,document_ref,country,submitted_at,status,risk_level,notes) VALUES(?,?,?,?,?, 'pending', ?, ?)`)
    .run(id, document_type, document_ref, country, nowISO(), risk_level, notes).lastInsertRowid;
  db.prepare(`UPDATE users SET kyc_status='pending' WHERE id=?`).run(id);
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'kyc.submitted_on_behalf', entityType: 'kyc', entityId: kid, ip: req.ip });
  res.json({ ok: true, id: kid });
});

// ---------------- facilities & mining rigs ----------------
admin.get('/facilities', (req, res) => {
  const rows = db.prepare(`
    SELECT f.*, COUNT(r.id) rigs,
      SUM(CASE WHEN r.status='mining' THEN 1 ELSE 0 END) mining,
      SUM(CASE WHEN r.status IN ('fault','maintenance','offline') THEN 1 ELSE 0 END) issues
    FROM facilities f LEFT JOIN rigs r ON r.facility_id=f.id GROUP BY f.id`).all();
  res.json(rows);
});

admin.put('/facilities/:id', (req, res) => {
  const id = Number(req.params.id);
  const f = db.prepare('SELECT * FROM facilities WHERE id=?').get(id);
  if (!f) return res.status(404).json({ error: 'Not found' });
  const { name = f.name, location = f.location, power_source = f.power_source, contracted_power_kw = f.contracted_power_kw, avg_pue = f.avg_pue, photo = f.photo, status = f.status } = req.body;
  db.prepare('UPDATE facilities SET name=?,location=?,power_source=?,contracted_power_kw=?,avg_pue=?,photo=?,status=? WHERE id=?')
    .run(name, location, power_source, num(contracted_power_kw), num(avg_pue), photo, status, id);
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'facility.update', entityType: 'facility', entityId: id, ip: req.ip });
  res.json({ ok: true });
});

admin.get('/rigs', (req, res) => {
  const { facility, model, status, listed, q, sort } = req.query;
  let sql = `
    SELECT r.*, f.name facility_name, m.model, m.manufacturer, m.nominal_hashrate_ths, m.algorithm,
      (SELECT rr.hashrate_ths FROM rig_readings rr WHERE rr.rig_id=r.id ORDER BY read_at DESC LIMIT 1) live_ths,
      (SELECT rr.temperature_c FROM rig_readings rr WHERE rr.rig_id=r.id ORDER BY read_at DESC LIMIT 1) live_temp,
      (SELECT rr.source FROM rig_readings rr WHERE rr.rig_id=r.id ORDER BY read_at DESC LIMIT 1) live_source,
      (SELECT COUNT(*) FROM contracts ct WHERE ct.rig_id=r.id AND ct.status='active') active_contracts
    FROM rigs r JOIN facilities f ON f.id=r.facility_id JOIN miner_models m ON m.id=r.model_id WHERE 1=1`;
  const params = {};
  if (facility) { sql += ' AND r.facility_id=@facility'; params.facility = Number(facility); }
  if (model) { sql += ' AND r.model_id=@model'; params.model = Number(model); }
  if (status) { sql += ' AND r.status=@status'; params.status = status; }
  if (listed !== undefined && listed !== '') { sql += ' AND r.listed_for_rent=@listed'; params.listed = Number(listed); }
  if (q) { sql += ' AND (r.tag LIKE @q OR r.serial LIKE @q)'; params.q = `%${q}%`; }
  sql += { price: ' ORDER BY r.rental_price_per_day DESC', tag: ' ORDER BY r.tag', hashrate: ' ORDER BY m.nominal_hashrate_ths DESC' }[sort] || ' ORDER BY r.tag';
  res.json(db.prepare(sql).all(params));
});

admin.get('/rigs/:id', (req, res) => {
  const id = Number(req.params.id);
  const rig = db.prepare(`
    SELECT r.*, f.name facility_name, m.model, m.manufacturer, m.nominal_hashrate_ths, m.power_watts, m.efficiency_j_per_gh
    FROM rigs r JOIN facilities f ON f.id=r.facility_id JOIN miner_models m ON m.id=r.model_id WHERE r.id=?`).get(id);
  if (!rig) return res.status(404).json({ error: 'Not found' });
  const readings = db.prepare('SELECT * FROM rig_readings WHERE rig_id=? ORDER BY read_at DESC LIMIT 96').all(id);
  const events = db.prepare('SELECT * FROM rig_events WHERE rig_id=? ORDER BY occurred_at DESC').all(id);
  const contracts = db.prepare(`SELECT c.*, u.name customer FROM contracts c JOIN users u ON u.id=c.user_id WHERE c.rig_id=? ORDER BY c.start_date DESC`).all(id);
  res.json({ rig, readings, events, contracts });
});

admin.put('/rigs/:id', (req, res) => {
  const id = Number(req.params.id);
  const r = db.prepare('SELECT * FROM rigs WHERE id=?').get(id);
  if (!r) return res.status(404).json({ error: 'Not found' });
  const { status = r.status, listed_for_rent = r.listed_for_rent, rental_price_per_day = r.rental_price_per_day, commissioning_note = r.commissioning_note, pool_name = r.pool_name, firmware = r.firmware } = req.body;
  if (!['mining', 'idle', 'maintenance', 'fault', 'offline'].includes(status)) return res.status(400).json({ error: 'Bad status' });
  db.prepare('UPDATE rigs SET status=?, listed_for_rent=?, rental_price_per_day=?, commissioning_note=?, pool_name=?, firmware=? WHERE id=?')
    .run(status, Number(listed_for_rent) ? 1 : 0, num(rental_price_per_day), commissioning_note, pool_name, firmware, id);
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'rig.update', entityType: 'rig', entityId: id, detail: `status=${status} listed=${listed_for_rent}`, ip: req.ip });
  res.json({ ok: true });
});

admin.post('/rigs', (req, res) => {
  const { tag, facility_id, model_id, serial, purchase_date, pool_name, rack_position } = req.body;
  if (!tag || !facility_id || !model_id || !serial) return res.status(400).json({ error: 'tag, facility_id, model_id, serial are required' });
  try {
    const id = db.prepare(`INSERT INTO rigs(tag,facility_id,model_id,serial,purchase_date,pool_url,pool_name,firmware,ip_address,rack_position,status,listed_for_rent,rental_price_per_day)
                           VALUES(?,?,?,?,?,?,?, 'unknown', 'dhcp', ?, 'idle', 0, NULL)`)
      .run(tag, Number(facility_id), Number(model_id), serial, purchase_date || nowISO().slice(0, 10),
        `stratum+tcp://${String(pool_name || 'pool').toLowerCase().replace(/[^a-z0-9]/g, '')}.pool:3333`, pool_name || 'Unassigned', rack_position || '—').lastInsertRowid;
    logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'rig.create', entityType: 'rig', entityId: id, detail: tag, ip: req.ip });
    res.json({ ok: true, id });
  } catch (e) { res.status(409).json({ error: 'Duplicate tag or serial' }); }
});

admin.post('/rigs/bulk', (req, res) => {
  const ids = bulkIds(req);
  const { action, ...vals } = req.body;
  const tx = db.transaction(() => {
    for (const id of ids) {
      if (action === 'set_status') db.prepare('UPDATE rigs SET status=? WHERE id=?').run(vals.status, id);
      else if (action === 'list') db.prepare('UPDATE rigs SET listed_for_rent=1 WHERE id=? AND status=\'mining\'').run(id);
      else if (action === 'unlist') db.prepare('UPDATE rigs SET listed_for_rent=0 WHERE id=?').run(id);
      else if (action === 'price_pct') db.prepare('UPDATE rigs SET rental_price_per_day=ROUND(rental_price_per_day*(1+?),2) WHERE id=?').run(Number(vals.pct) / 100, id);
      else if (action === 'recalc') { /* handled after */ }
      else throw { status: 400, message: 'Unknown bulk action' };
      logAudit({ actorUserId: req.user.id, actor: req.user.email, action: `rigs.bulk.${action}`, entityType: 'rig', entityId: id, ip: req.ip });
    }
  });
  tx();
  if (action === 'recalc') recalcPrices();
  res.json({ ok: true, affected: ids.length });
});

admin.post('/rigs/:id/events', (req, res) => {
  const id = Number(req.params.id);
  const { kind, severity = 'info', title, detail = '', technician = req.user.name } = req.body;
  if (!kind || !title) return res.status(400).json({ error: 'kind and title required' });
  const eid = db.prepare('INSERT INTO rig_events(rig_id,occurred_at,kind,severity,title,detail,technician) VALUES(?,?,?,?,?,?,?)')
    .run(id, nowISO(), kind, severity, title, detail, technician).lastInsertRowid;
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'rig.event_add', entityType: 'rig_event', entityId: eid, ip: req.ip });
  res.json({ ok: true, id: eid });
});

// ---------------- miner products (models) ----------------
admin.get('/models', (req, res) => {
  const rows = db.prepare(`
    SELECT m.*, COUNT(r.id) owned, SUM(r.listed_for_rent) listed,
      (SELECT AVG(rr.hashrate_ths) FROM rigs r2 JOIN rig_readings rr ON rr.rig_id=r2.id WHERE r2.model_id=m.id AND rr.read_at>=datetime('now','-7 day')) measured_avg_ths
    FROM miner_models m LEFT JOIN rigs r ON r.model_id=m.id GROUP BY m.id`).all();
  res.json(rows);
});

admin.put('/models/:id', (req, res) => {
  const id = Number(req.params.id);
  const m = db.prepare('SELECT * FROM miner_models WHERE id=?').get(id);
  if (!m) return res.status(404).json({ error: 'Not found' });
  const b = req.body;
  db.prepare(`UPDATE miner_models SET manufacturer=?, model=?, algorithm=?, nominal_hashrate_ths=?, hashrate_tolerance_pct=?,
              power_watts=?, efficiency_j_per_gh=?, coin=?, release_year=?, photo=?, description=? WHERE id=?`)
    .run(b.manufacturer ?? m.manufacturer, b.model ?? m.model, b.algorithm ?? m.algorithm, num(b.nominal_hashrate_ths) ?? m.nominal_hashrate_ths,
      num(b.hashrate_tolerance_pct) ?? m.hashrate_tolerance_pct, num(b.power_watts) ?? m.power_watts, num(b.efficiency_j_per_gh) ?? m.efficiency_j_per_gh,
      b.coin ?? m.coin, num(b.release_year) ?? m.release_year, b.photo ?? m.photo, b.description ?? m.description, id);
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'model.update', entityType: 'miner_model', entityId: id, ip: req.ip });
  res.json({ ok: true });
});

// ---------------- deposits & withdrawals ----------------
admin.get('/transactions', (req, res) => {
  const { type, status, currency, q, from, to, userId } = req.query;
  let sql = `SELECT t.*, u.name, u.email, u.kyc_status FROM transactions t JOIN users u ON u.id=t.user_id WHERE 1=1`;
  const params = {};
  if (type) { sql += ' AND t.type=@type'; params.type = type; }
  if (status) { sql += ' AND t.status=@status'; params.status = status; }
  if (currency) { sql += ' AND t.currency=@currency'; params.currency = currency; }
  if (userId) { sql += ' AND t.user_id=@userId'; params.userId = Number(userId); }
  if (from) { sql += ' AND date(t.created_at)>=@from'; params.from = from; }
  if (to) { sql += ' AND date(t.created_at)<=@to'; params.to = to; }
  if (q) { sql += ' AND (t.reference LIKE @q OR u.name LIKE @q OR u.email LIKE @q OR t.address LIKE @q)'; params.q = `%${q}%`; }
  sql += ' ORDER BY t.created_at DESC LIMIT 1000';
  res.json(db.prepare(sql).all(params));
});

admin.post('/transactions/bulk', (req, res) => {
  const ids = bulkIds(req);
  const { action, note } = req.body;
  const allowed = {
    approve: ['processing'], reject: ['processing', 'approved'], mark_completed: ['approved', 'processing'],
  };
  const map = { approve: 'approved', reject: 'rejected', mark_completed: 'completed' };
  const target = map[action];
  if (!target) return res.status(400).json({ error: 'Unknown action' });
  const getT = db.prepare('SELECT * FROM transactions WHERE id=?');
  const setS = db.prepare('UPDATE transactions SET status=?, settled_at=?, note=COALESCE(?, note) WHERE id=?');
  const adjust = db.prepare('UPDATE wallets SET balance=ROUND(balance+?,8) WHERE id=?');
  const tx = db.transaction(() => {
    let affected = 0;
    for (const id of ids) {
      const t = getT.get(id);
      if (!t || !allowed[action].includes(t.status)) continue;
      setS.run(target, target === 'completed' ? nowISO() : null, note || null, id);
      // rejection refunds the held amount back to the wallet
      if (action === 'reject' && t.direction === 'debit') adjust.run(t.amount, t.wallet_id);
      notify(t.user_id, {
        kind: 'transaction',
        severity: action === 'reject' ? 'warning' : 'info',
        title: `${t.type} ${target}`,
        body: `${t.reference || 'Tx #' + t.id}: ${t.amount} ${t.currency} → ${target}${note ? ' — ' + note : ''}`,
      });
      logAudit({ actorUserId: req.user.id, actor: req.user.email, action: `transactions.${action}`, entityType: 'transaction', entityId: id, detail: note || '', ip: req.ip });
      affected++;
    }
    return affected;
  });
  res.json({ ok: true, affected: tx() });
});

// ---------------- financial reconciliation ----------------
admin.get('/reconciliation', (req, res) => {
  const users = db.prepare(`SELECT id, name, email FROM users WHERE role='customer'`).all();
  const rows = [];
  for (const u of users) for (const w of reconcileUser(u.id)) rows.push({ user: u.name, email: u.email, ...w });
  const unmatchedPayouts = db.prepare(`
    SELECT t.* FROM transactions t WHERE t.type='mining_earning' AND NOT EXISTS (
      SELECT 1 FROM earnings e WHERE e.user_id=t.user_id AND abs(e.btc_value - t.amount) < 1e-9
    ) LIMIT 100`).all();
  const totals = db.prepare(`
    SELECT
      (SELECT COALESCE(SUM(total_value),0) FROM contracts WHERE status IN ('active','completed')) contract_bookings,
      (SELECT COALESCE(SUM(paid),0) FROM contracts WHERE status IN ('active','completed')) contract_paid,
      (SELECT COALESCE(SUM(amount),0) FROM transactions WHERE type='rental_charge' AND status='completed') rental_charges,
      (SELECT COALESCE(SUM(amount),0) FROM transactions WHERE type='deposit' AND status='completed') deposits_in,
      (SELECT COALESCE(SUM(amount),0) FROM transactions WHERE type='withdrawal' AND status='completed') withdrawals_out,
      (SELECT COALESCE(SUM(usd_value),0) FROM earnings) earnings_usd_ledger`).get();
  res.json({ rows, unmatchedPayouts, totals, generatedAt: nowISO() });
});

// ---------------- KYC & compliance ----------------
admin.get('/kyc', (req, res) => {
  const { status, risk } = req.query;
  let sql = `SELECT k.*, u.name, u.email, u.kyc_status user_kyc FROM kyc_records k JOIN users u ON u.id=k.user_id WHERE 1=1`;
  const params = {};
  if (status) { sql += ' AND k.status=@status'; params.status = status; }
  if (risk) { sql += ' AND k.risk_level=@risk'; params.risk = risk; }
  sql += ' ORDER BY k.submitted_at DESC';
  res.json(db.prepare(sql).all(params));
});

admin.post('/kyc/:id/decision', (req, res) => {
  const id = Number(req.params.id);
  const rec = db.prepare('SELECT * FROM kyc_records WHERE id=?').get(id);
  if (!rec) return res.status(404).json({ error: 'Not found' });
  const { decision, notes = '' } = req.body;
  if (!['approved', 'rejected'].includes(decision)) return res.status(400).json({ error: 'decision must be approved|rejected' });
  const tx = db.transaction(() => {
    db.prepare('UPDATE kyc_records SET status=?, reviewed_at=?, reviewer=?, notes=? WHERE id=?').run(decision, nowISO(), req.user.email, notes, id);
    db.prepare('UPDATE users SET kyc_status=? WHERE id=?').run(decision, rec.user_id);
    notify(rec.user_id, {
      kind: 'alert', severity: decision === 'approved' ? 'info' : 'warning',
      title: `KYC ${decision}`, body: decision === 'approved' ? 'Your identity verification was approved. Renting and withdrawals are unlocked.' : `Your KYC application was rejected. ${notes}`.trim(),
    });
    logAudit({ actorUserId: req.user.id, actor: req.user.email, action: `kyc.${decision}`, entityType: 'kyc', entityId: id, detail: notes, ip: req.ip });
  });
  tx();
  res.json({ ok: true });
});

// ---------------- platform configuration ----------------
admin.get('/settings', (req, res) => {
  res.json(db.prepare('SELECT * FROM settings ORDER BY key').all());
});

admin.put('/settings', (req, res) => {
  const allowed = ['site_name', 'power_cost_usd_kwh', 'rental_margin_pct', 'withdrawal_min_usd', 'withdrawal_fee_pct',
    'deposit_min_usd', 'btc_required_confirmations', 'telemetry_mode', 'maintenance_window', 'session_timeout_min', 'two_factor_required'];
  const changes = [];
  for (const [k, v] of Object.entries(req.body || {})) {
    if (!allowed.includes(k)) continue;
    const old = getSetting(k);
    setSetting(k, String(v));
    changes.push(`${k}: ${old} → ${v}`);
  }
  if (req.body.rental_margin_pct !== undefined || req.body.power_cost_usd_kwh !== undefined) recalcPrices();
  logAudit({ actorUserId: req.user.id, actor: req.user.email, action: 'settings.update', entityType: 'settings', detail: changes.join('; '), ip: req.ip });
  res.json({ ok: true, changes });
});

// ---------------- security & audit logs ----------------
admin.get('/audit', (req, res) => {
  const { actor, action, entity_type, from, to, q } = req.query;
  let sql = `SELECT a.*, u.name actor_name FROM audit_logs a LEFT JOIN users u ON u.id=a.actor_user_id WHERE 1=1`;
  const params = {};
  if (actor) { sql += ' AND (a.actor LIKE @actor OR u.name LIKE @actor)'; params.actor = `%${actor}%`; }
  if (action) { sql += ' AND a.action LIKE @action'; params.action = `%${action}%`; }
  if (entity_type) { sql += ' AND a.entity_type=@entity_type'; params.entity_type = entity_type; }
  if (from) { sql += ' AND date(a.created_at)>=@from'; params.from = from; }
  if (to) { sql += ' AND date(a.created_at)<=@to'; params.to = to; }
  if (q) { sql += ' AND (a.detail LIKE @q OR a.entity_id LIKE @q)'; params.q = `%${q}%`; }
  sql += ' ORDER BY a.created_at DESC LIMIT 1000';
  res.json(db.prepare(sql).all(params));
});

admin.get('/security', (req, res) => {
  const byAction = db.prepare(`SELECT action, COUNT(*) n FROM audit_logs GROUP BY action ORDER BY n DESC LIMIT 20`).all();
  const recentLogins = db.prepare(`SELECT a.*, u.name FROM audit_logs a LEFT JOIN users u ON u.id=a.actor_user_id WHERE a.action='auth.login' ORDER BY a.created_at DESC LIMIT 25`).all();
  const admins = db.prepare(`SELECT id,name,email,created_at FROM users WHERE role='admin'`).all();
  res.json({
    byAction, recentLogins, admins,
    config: {
      two_factor_required: getSetting('two_factor_required'),
      session_timeout_min: getSetting('session_timeout_min'),
      telemetry_mode: getSetting('telemetry_mode'),
    },
    openAlerts: db.prepare(`SELECT COUNT(*) c FROM rig_events WHERE resolved_at IS NULL AND severity IN ('warning','critical')`).get().c,
  });
});
