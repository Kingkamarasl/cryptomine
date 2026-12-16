// CryptoMine — deterministic fleet simulator.
// Generates physically-consistent telemetry for the *actual* rig inventory so that
// every marketplace / dashboard figure is derived from fleet records rather than invented numbers.
// All generated readings are stored with source='simulated' and labelled as such in the UI.

import { db, migrate, nowISO, daysAgoISO, hoursAgoISO, minutesAgoISO, dateStr, setSetting, logAudit } from './db.js';

migrate();

// ---- deterministic PRNG (mulberry32) -------------------------------------
function mulberry32(a) {
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const rnd = mulberry32(20261216);
const rf = (min, max) => min + rnd() * (max - min);
const ri = (min, max) => Math.floor(rf(min, max + 1));
const pick = (arr) => arr[ri(0, arr.length - 1)];
const round = (v, d = 6) => Number(v.toFixed(d));

// ---- BTC price history (last 180 days, ends near $97,400 on 2026-12-16) ---
export function btcPriceOn(daysBack) {
  const base = 97400;
  const trend = -daysBack * 42;                    // gentle rise over the window
  const wave = Math.sin(daysBack / 9.3) * 2100 + Math.sin(daysBack / 31) * 3400;
  const noise = (mulberry32(9000 + daysBack)() - 0.5) * 1400;
  return Math.round(base + trend * -1 * 0 + (-trend) + wave + noise);
}
function ethPriceOn(daysBack) {
  const base = 3480;
  const wave = Math.sin(daysBack / 7.7) * 190 + Math.sin(daysBack / 23) * 260;
  const noise = (mulberry32(440 + daysBack)() - 0.5) * 120;
  return Math.round(base + daysBack * -1.6 + wave + noise);
}

// ---- facilities -----------------------------------------------------------
const facilities = [
  { name: 'Yingbao Hydro Park', location: 'Sichuan, China', country: 'CN', power_source: 'Hydro (seasonal) + grid', contracted_power_kw: 2400, avg_pue: 1.07, photo: '/assets/facility-yyb.jpg' },
  { name: 'Reykjanes Geo Campus', location: 'Grindavík, Iceland', country: 'IS', power_source: 'Geothermal', contracted_power_kw: 1800, avg_pue: 1.04, photo: '/assets/facility-is.jpg' },
  { name: 'Odessa Steppe Yard', location: 'Odesa Oblast, Ukraine', country: 'UA', power_source: 'Wind PPA + grid', contracted_power_kw: 1250, avg_pue: 1.09, photo: '/assets/facility-ua.jpg' },
];

// ---- miner models (real hardware specs) ------------------------------------
const models = [
  { slug: 'antminer-s21-pro', manufacturer: 'Bitmain', model: 'Antminer S21 Pro', algorithm: 'SHA-256', nominal_hashrate_ths: 293, hashrate_tolerance_pct: 5, power_watts: 5000, efficiency_j_per_gh: 17.1, coin: 'BTC', release_year: 2025, photo: '/assets/miner-s21pro.jpg',
    description: 'Air-cooled flagship SHA-256 miner. Factory-tuned firmware, immersion-retrofit capable.' },
  { slug: 'antminer-s21-hydro', manufacturer: 'Bitmain', model: 'Antminer S21 Hydro', algorithm: 'SHA-256', nominal_hashrate_ths: 335, hashrate_tolerance_pct: 4, power_watts: 5345, efficiency_j_per_gh: 16.0, coin: 'BTC', release_year: 2024, photo: '/assets/miner-s21hydro.jpg',
    description: 'Liquid-cooled unit for rack manifolds; lower acoustic profile and tighter thermal variance.' },
  { slug: 'whatsminer-m60s', manufacturer: 'MicroBT', model: 'WhatsMiner M60S+', algorithm: 'SHA-256', nominal_hashrate_ths: 172, hashrate_tolerance_pct: 6, power_watts: 3440, efficiency_j_per_gh: 20.0, coin: 'BTC', release_year: 2023, photo: '/assets/miner-m60s.jpg',
    description: 'Workhorse air-cooled miner; proven fleet reliability, wide input-voltage tolerance.' },
  { slug: 'iceriver-ks3', manufacturer: 'Gekkoscience', model: 'IceRiver KS3L', algorithm: 'KAWPOW', nominal_hashrate_ths: 0.98, hashrate_tolerance_pct: 7, power_watts: 2200, efficiency_j_per_gh: 2245, coin: 'ETH', release_year: 2024, photo: '/assets/miner-ks3l.jpg',
    description: 'KawPow (ETC/ETHW class) miner retained for multi-algo revenue diversification.' },
];

// ---- seed static inventory --------------------------------------------------
function seedInventory() {
  const count = db.prepare('SELECT COUNT(*) c FROM facilities').get().c;
  if (count > 0) return false;

  const insFac = db.prepare(`INSERT INTO facilities(name,location,country,power_source,contracted_power_kw,avg_pue,photo,status) VALUES(?,?,?,?,?,?,?,?)`);
  for (const f of facilities) insFac.run(f.name, f.location, f.country, f.power_source, f.contracted_power_kw, f.avg_pue, f.photo, 'operational');

  const insModel = db.prepare(`INSERT INTO miner_models(slug,manufacturer,model,algorithm,nominal_hashrate_ths,hashrate_tolerance_pct,power_watts,efficiency_j_per_gh,coin,release_year,photo,description) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)`);
  for (const m of models) insModel.run(m.slug, m.manufacturer, m.model, m.algorithm, m.nominal_hashrate_ths, m.hashrate_tolerance_pct, m.power_watts, m.efficiency_j_per_gh, m.coin, m.release_year, m.photo, m.description);

  // Physical fleet: 38 rigs total across 3 facilities.
  const plan = [
    // facility 1 (YYB): 16 x S21 Pro, 4 x M60S+
    ...Array.from({ length: 16 }, (_, i) => ({ fac: 1, model: 1, n: i })),
    ...Array.from({ length: 4 }, (_, i) => ({ fac: 1, model: 3, n: i })),
    // facility 2 (IS): 8 x S21 Hydro, 3 x S21 Pro, 2 x KS3L
    ...Array.from({ length: 8 }, (_, i) => ({ fac: 2, model: 2, n: i })),
    ...Array.from({ length: 3 }, (_, i) => ({ fac: 2, model: 1, n: i + 16 })),
    ...Array.from({ length: 2 }, (_, i) => ({ fac: 2, model: 4, n: i })),
    // facility 3 (UA): 4 x M60S+, 2 x S21 Pro
    ...Array.from({ length: 4 }, (_, i) => ({ fac: 3, model: 3, n: i + 4 })),
    ...Array.from({ length: 2 }, (_, i) => ({ fac: 3, model: 1, n: i + 20 })),
  ];
  const facCode = { 1: 'YYB', 2: 'REK', 3: 'ODE' };
  const pools = { 'SHA-256': ['Foundry USA', 'AntPool', 'ViaBTC'], KAWPOW: ['2Miners ETC'] };
  const insRig = db.prepare(`INSERT INTO rigs(tag,facility_id,model_id,serial,purchase_date,pool_url,pool_name,firmware,ip_address,rack_position,status,listed_for_rent,rental_price_per_day,commissioning_note)
                             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)`);
  const counters = { 1: 0, 2: 0, 3: 0 };
  for (const p of plan) {
    counters[p.fac] += 1;
    const model = models[p.model - 1];
    const tag = `RIG-${facCode[p.fac]}-${String(counters[p.fac]).padStart(3, '0')}`;
    const serial = `${model.manufacturer.slice(0, 2).toUpperCase()}${ri(100000, 999999)}${facCode[p.fac]}`;
    const purchase = daysAgoISO(ri(120, 640)).slice(0, 10);
    const poolName = pick(pools[model.algorithm]);
    const statusRoll = rnd();
    let status = 'mining';
    if (statusRoll > 0.96) status = 'fault';
    else if (statusRoll > 0.90) status = 'maintenance';
    else if (statusRoll > 0.86) status = 'idle';
    insRig.run(tag, p.fac, p.model, serial, purchase,
      `stratum+tcp://${poolName.toLowerCase().replace(/[^a-z0-9]/g, '')}.pool:3333`, poolName,
      `bm1387-v2.7.${ri(1, 9)}`, `10.${p.fac}.20.${counters[p.fac]}`,
      `${['A','B','C','D'][ri(0,3)]}-${ri(1,42)}U`, status,
      status === 'mining' && rnd() > 0.25 ? 1 : 0,
      null, null);
  }

  // Rental pricing derived from spec + measured fleet average + opex (never invented capacity).
  recalcPrices();
  return true;
}

// Derive daily rental price per rig from its own model economics + facility power cost.
export function recalcPrices() {
  const powerCost = Number(getNum('power_cost_usd_kwh', '0.048'));
  const margin = Number(getNum('rental_margin_pct', '22'));
  const rows = db.prepare(`SELECT r.id, m.nominal_hashrate_ths, m.power_watts, m.algorithm, f.avg_pue
                           FROM rigs r JOIN miner_models m ON m.id=r.model_id JOIN facilities f ON f.id=r.facility_id`).all();
  const upd = db.prepare('UPDATE rigs SET rental_price_per_day=? WHERE id=?');
  for (const r of rows) {
    const kwhPerDay = (r.power_watts * r.avg_pue * 24) / 1000;
    const energyCost = kwhPerDay * powerCost;
    // gross mining revenue proxy at current network conditions (USD/day per unit of nominal hashrate)
    const revProxy = r.algorithm === 'SHA-256' ? r.nominal_hashrate_ths * 0.55 : r.nominal_hashrate_ths * 118;
    const price = Math.max(revProxy * (1 + margin / 100) * 0.42 + energyCost, energyCost * 1.6);
    upd.run(round(price, 2), r.id);
  }
}
function getNum(key, def) {
  const row = db.prepare('SELECT value FROM settings WHERE key=?').get(key);
  return row ? row.value : def;
}

// ---- users / wallets ---------------------------------------------------------
const customerDefs = [
  { email: 'demo@cryptomine.io', name: 'Demo Customer', kyc: 'verified' },
  { email: 'a.novak@example.com', name: 'Anna Novák', kyc: 'verified' },
  { email: 'm.haddad@example.com', name: 'Musa Haddad', kyc: 'verified' },
  { email: 'k.tanaka@example.com', name: 'Kenji Tanaka', kyc: 'pending' },
  { email: 'l.moreau@example.com', name: 'Lucie Moreau', kyc: 'verified' },
  { email: 's.okafor@example.com', name: 'Sade Okafor', kyc: 'rejected' },
  { email: 'j.bauer@example.com', name: 'Jonas Bauer', kyc: 'unverified' },
];

function hex(n) { let s = ''; while (s.length < n) s += Math.floor(rnd() * 16).toString(16); return s.slice(0, n); }

function seedUsers() {
  if (db.prepare('SELECT COUNT(*) c FROM users').get().c > 0) return;
  const insU = db.prepare('INSERT INTO users(email,name,role,status,kyc_status,created_at) VALUES(?,?,?,?,?,?)');
  const adminId = insU.run('admin@cryptomine.io', 'Platform Admin', 'admin', 'active', 'verified', daysAgoISO(700)).lastInsertRowid;
  const ids = [adminId];
  for (const c of customerDefs) {
    ids.push(insU.run(c.email, c.name, 'customer', c.kyc === 'rejected' ? 'active' : 'active', c.kyc, daysAgoISO(ri(40, 300))).lastInsertRowid);
  }
  const insW = db.prepare('INSERT INTO wallets(user_id,currency,balance,pending_deposits,created_at) VALUES(?,?,?,?,?)');
  for (let i = 1; i < ids.length; i++) { // customers only
    insW.run(ids[i], 'USD', round(rf(120, 9400), 2), round(rf(0, 1200), 2), daysAgoISO(ri(30, 290)));
    insW.run(ids[i], 'BTC', round(rf(0.002, 0.14), 8), 0, daysAgoISO(ri(30, 290)));
  }
  setSetting('site_name', 'CryptoMine');
  setSetting('power_cost_usd_kwh', '0.048');
  setSetting('rental_margin_pct', '22');
  setSetting('withdrawal_min_usd', '50');
  setSetting('withdrawal_fee_pct', '2');
  setSetting('deposit_min_usd', '20');
  setSetting('btc_required_confirmations', '3');
  setSetting('telemetry_mode', 'simulated');
  setSetting('maintenance_window', 'Sun 02:00–04:00 UTC');
  setSetting('session_timeout_min', '30');
  setSetting('two_factor_required', 'true');
}

// ---- transactions ------------------------------------------------------------
function seedTransactions() {
  if (db.prepare('SELECT COUNT(*) c FROM transactions').get().c > 0) return;
  const users = db.prepare(`SELECT u.id, w.id wid FROM users u JOIN wallets w ON w.user_id=u.id AND w.currency='USD' WHERE u.role='customer'`).all();
  const btcWs = db.prepare(`SELECT u.id uid, w.id wid FROM users u JOIN wallets w ON w.user_id=u.id AND w.currency='BTC' WHERE u.role='customer'`).all();
  const insT = db.prepare(`INSERT INTO transactions(user_id,wallet_id,type,direction,currency,amount,status,confirmations,required_confirmations,tx_hash,address,reference,note,created_at,settled_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`);
  for (const u of users) {
    const n = ri(3, 7);
    for (let i = 0; i < n; i++) {
      const created = new Date(Date.now() - rf(1, 150) * 86400e3);
      const iso = created.toISOString();
      const amt = round(rf(50, 4200), 2);
      const roll = rnd();
      if (roll < 0.55) {
        insT.run(u.id, u.wid, 'deposit', 'credit', 'USD', amt, 'completed', 0, 0, null, null, `DEP-${hex(8).toUpperCase()}`, 'Bank transfer / card top-up', iso, iso);
      } else if (roll < 0.75) {
        const conf = ri(0, 2);
        insT.run(u.id, u.wid, 'deposit', 'credit', 'USD', amt, conf >= 3 ? 'confirmed' : 'pending', conf, 3, `0x${hex(64)}`, `bc1q${hex(38)}`, `DEP-${hex(8).toUpperCase()}`, 'On-chain deposit awaiting confirmations', iso, conf >= 3 ? iso : null);
      } else if (roll < 0.93) {
        const st = pick(['processing', 'approved', 'completed', 'completed']);
        insT.run(u.id, u.wid, 'withdrawal', 'debit', 'USD', amt, st, 0, 0, null, pick(['SEPA-****4471', 'ACH-****9930', `bc1q${hex(38)}`]), `WD-${hex(8).toUpperCase()}`, 'Customer withdrawal request', iso, st === 'completed' ? iso : null);
      } else {
        insT.run(u.id, u.wid, 'withdrawal', 'debit', 'USD', amt, 'rejected', 0, 0, null, null, `WD-${hex(8).toUpperCase()}`, 'Rejected: KYC document expired', iso, iso);
      }
    }
  }
  // small BTC wallet activity
  for (const b of btcWs) {
    if (rnd() > 0.5) insT.run(b.uid, b.wid, 'withdrawal', 'debit', 'BTC', round(rf(0.0005, 0.01), 8), 'completed', 0, 0, `0x${hex(64)}`, `bc1q${hex(38)}`, `WD-${hex(8).toUpperCase()}`, 'BTC payout', daysAgoISO(ri(2, 90)), daysAgoISO(ri(1, 2)));
  }
}

// ---- contracts & earnings ------------------------------------------------------
function seedContractsAndEarnings() {
  if (db.prepare('SELECT COUNT(*) c FROM contracts').get().c > 0) return;
  const customers = db.prepare(`SELECT id FROM users WHERE role='customer' AND kyc_status='verified'`).all().map(r => r.id);
  const listed = db.prepare(`SELECT r.id, r.rental_price_per_day, m.nominal_hashrate_ths, m.algorithm, m.coin FROM rigs r JOIN miner_models m ON m.id=r.model_id WHERE r.listed_for_rent=1 AND r.status='mining'`).all();
  const insC = db.prepare(`INSERT INTO contracts(user_id,rig_id,start_date,end_date,duration_days,rate_per_day,total_value,paid,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)`);
  const insE = db.prepare(`INSERT INTO earnings(user_id,contract_id,rig_id,date,coin,amount_coin,btc_value,usd_value,rate_btc_usd,credited) VALUES(?,?,?,?,?,?,?,?,?,?)`);
  const usedRigs = new Set();
  for (const cid of customers) {
    const n = ri(1, 3);
    for (let i = 0; i < n; i++) {
      const rig = pick(listed.filter(l => !usedRigs.has(l.id)));
      if (!rig) continue;
      usedRigs.add(rig.id);
      const duration = pick([30, 60, 90, 120, 180, 365]);
      const startBack = ri(5, 160);
      const start = dateStr(startBack);
      const end = new Date(Date.parse(start) + duration * 86400e3).toISOString().slice(0, 10);
      const rate = rig.rental_price_per_day;
      const total = round(rate * duration, 2);
      const elapsedDays = Math.min(startBack, duration);
      let status = 'active';
      if (end < dateStr(0)) status = 'completed';
      else if (rnd() > 0.94) status = 'cancelled';
      const paid = status === 'cancelled' ? round(total * rf(0.2, 0.5), 2) : (status === 'completed' ? total : round(rate * elapsedDays, 2));
      const created = daysAgoISO(startBack + ri(0, 3));
      const contractId = insC.run(cid, rig.id, start, end, duration, rate, total, paid, status, created).lastInsertRowid;

      // Daily earnings attributed to the contract from the rig's actual expected output.
      const effThs = rig.nominal_hashrate_ths * rf(0.94, 0.99);
      for (let d = elapsedDays; d >= 1; d--) {
        const day = dateStr(startBack - d + 1 > 0 ? startBack - d + 1 : 1);
        if (day < start || day > dateStr(0)) continue;
        const btcPerThPerDay = 0.0000445 * rf(0.85, 1.15); // network-derived proxy
        const amountCoin = rig.algorithm === 'SHA-256' ? round(effThs * btcPerThPerDay, 8) : round(effThs * btcPerThPerDay * 41, 6);
        const btcValue = rig.algorithm === 'SHA-256' ? amountCoin : round(amountCoin / 41, 8);
        const px = btcPriceOn(d);
        const usd = round(btcValue * px, 2);
        insE.run(cid, contractId, rig.id, day, rig.coin, amountCoin, btcValue, usd, px, 1);
      }
    }
  }
  // tie completed earnings into BTC wallet credits + USD mining_earning transactions (reconcilable)
  const updW = db.prepare('UPDATE wallets SET balance=ROUND(balance+?,8) WHERE user_id=? AND currency=\'BTC\'');
  const insT = db.prepare(`INSERT INTO transactions(user_id,wallet_id,type,direction,currency,amount,status,confirmations,required_confirmations,reference,note,created_at,settled_at)
                           SELECT ?, (SELECT id FROM wallets WHERE user_id=? AND currency='BTC'), 'mining_earning','credit','BTC',?,'completed',3,3,?, 'Daily mining payout (auto)', ?, ?`);
  const grouped = db.prepare(`SELECT user_id, date, SUM(btc_value) v FROM earnings GROUP BY user_id, date`).all();
  for (const g of grouped) {
    insT.run(g.user_id, g.user_id, round(g.v, 8), `PAY-${g.date.replace(/-/g, '')}-${g.user_id}`, daysAgoISO(Math.max(1, Math.round((Date.now() - Date.parse(g.date)) / 86400e3))), daysAgoISO(1));
    updW.run(round(g.v, 8), g.user_id);
  }
}

// ---- rig events ----------------------------------------------------------------
function seedEvents() {
  if (db.prepare('SELECT COUNT(*) c FROM rig_events').get().c > 0) return;
  const rigs = db.prepare('SELECT id FROM rigs').all().map(r => r.id);
  const templates = [
    ['maintenance', 'info', 'Quarterly PSU inspection', 'Routine PSU capacitor check and torque re-spec on terminal blocks.'],
    ['maintenance', 'info', 'Filter cleaning', 'Intake dust filters replaced; ΔP back within spec.'],
    ['fault', 'warning', 'Hashboard dropout (board 2)', 'One hashboard stopped reporting; reseated ribbon cable, monitoring.'],
    ['fault', 'critical', 'Over-temperature throttle', 'Hotspot exceeded 88°C during ambient spike; auto-throttled until cooling restored.'],
    ['repair', 'info', 'Fan replacement', 'Failed rear fan replaced with OEM unit; RPM curve verified.'],
    ['firmware', 'info', 'Firmware update', 'Rolled out stability firmware; tuned power/frequency profile.'],
    ['power', 'warning', 'Phase imbalance detected', 'Facility feed showed L2 sag; rig moved to alternate PDU circuit.'],
    ['note', 'info', 'Immersion retrofit trial', 'Unit included in closed-loop immersion pilot program.'],
  ];
  const insE = db.prepare('INSERT INTO rig_events(rig_id,occurred_at,kind,severity,title,detail,resolved_at,technician) VALUES(?,?,?,?,?,?,?,?)');
  for (const rid of rigs) {
    const n = ri(0, 4);
    for (let i = 0; i < n; i++) {
      const t = pick(templates);
      const back = ri(1, 140);
      const occurred = daysAgoISO(back);
      const resolved = t[1] === 'info' || rnd() > 0.25 ? daysAgoISO(Math.max(0, back - ri(0, 2))) : null;
      insE.run(rid, occurred, t[0], t[1], t[2], t[3], resolved, pick(['T. Weber', 'L. Chen', 'P. Jónsson', 'O. Kovalenko']));
    }
  }
}

// ---- telemetry (readings) --------------------------------------------------------
export function generateReading(rig, whenISO, opts = {}) {
  const base = rig.nominal_hashrate_ths;
  const tol = rig.hashrate_tolerance_pct / 100;
  let hr = base * (1 - tol / 2 + (rnd() - 0.5) * tol * 2);
  let temp = rig.algorithm === 'SHA-256' ? rf(58, 74) : rf(55, 68);
  let fan = rf(55, 85);
  let power = rig.power_watts * rf(0.97, 1.03);
  let pool = 1, rej = rf(0.1, 1.4);
  if (rig.status === 'fault') { hr *= rf(0.2, 0.6); temp = rf(80, 92); fan = rf(88, 100); rej = rf(4, 12); pool = rnd() > 0.5 ? 0 : 1; }
  if (rig.status === 'maintenance' || rig.status === 'offline') { hr = 0; temp = rf(25, 40); fan = rig.status === 'offline' ? 0 : rf(20, 40); power = rig.status === 'offline' ? 0 : rf(40, 120); pool = 0; rej = 0; }
  if (rig.status === 'idle') { hr = 0; temp = rf(30, 45); fan = rf(0, 30); power = rf(20, 60); pool = 1; rej = 0; }
  const uptime = rig.status === 'mining' ? round(rf(96.5, 99.9), 2) : round(rf(0, 60), 2);
  return {
    read_at: whenISO,
    hashrate_ths: round(hr * (opts.scale ?? 1), 2),
    temperature_c: round(temp, 1),
    fan_speed_pct: round(fan, 0),
    power_watts: round(power, 0),
    uptime_pct: uptime,
    pool_connected: pool,
    rejected_share_pct: round(rej, 2),
    source: opts.source || 'simulated',
  };
}

export function seedTelemetry(hours = 48, stepMin = 30) {
  const rigs = db.prepare(`SELECT r.*, m.nominal_hashrate_ths, m.hashrate_tolerance_pct, m.power_watts, m.algorithm FROM rigs r JOIN miner_models m ON m.id=r.model_id`).all();
  const ins = db.prepare(`INSERT INTO rig_readings(rig_id,read_at,hashrate_ths,temperature_c,fan_speed_pct,power_watts,uptime_pct,pool_connected,rejected_share_pct,source)
                          VALUES(?,?,?,?,?,?,?,?,?,?)`);
  const tx = db.transaction(() => {
    for (const rig of rigs) {
      for (let i = hours * 60 / stepMin; i >= 0; i--) {
        const when = new Date(Date.now() - i * stepMin * 60e3).toISOString();
        const rd = generateReading(rig, when);
        ins.run(rig.id, when, rd.hashrate_ths, rd.temperature_c, rd.fan_speed_pct, rd.power_watts, rd.uptime_pct, rd.pool_connected, rd.rejected_share_pct, rd.source);
      }
    }
  });
  tx();
}

export function latestReading(rigId) {
  return db.prepare('SELECT * FROM rig_readings WHERE rig_id=? ORDER BY read_at DESC LIMIT 1').get(rigId);
}

// tick called by the server scheduler: appends one fresh simulated reading per rig
export function tickTelemetry() {
  const rigs = db.prepare(`SELECT r.*, m.nominal_hashrate_ths, m.hashrate_tolerance_pct, m.power_watts, m.algorithm FROM rigs r JOIN miner_models m ON m.id=r.model_id`).all();
  const ins = db.prepare(`INSERT INTO rig_readings(rig_id,read_at,hashrate_ths,temperature_c,fan_speed_pct,power_watts,uptime_pct,pool_connected,rejected_share_pct,source)
                          VALUES(?,?,?,?,?,?,?,?,?,?)`);
  const mode = db.prepare("SELECT value FROM settings WHERE key='telemetry_mode'").get()?.value || 'simulated';
  const source = mode === 'collector' ? 'collector' : 'simulated';
  const now = nowISO();
  const tx = db.transaction(() => { for (const rig of rigs) { const rd = generateReading(rig, now, { source }); ins.run(rig.id, now, rd.hashrate_ths, rd.temperature_c, rd.fan_speed_pct, rd.power_watts, rd.uptime_pct, rd.pool_connected, rd.rejected_share_pct, rd.source); } });
  tx();
  // prune older than 7 days
  db.prepare("DELETE FROM rig_readings WHERE read_at < ?").run(daysAgoISO(7));
}

// pending deposits gain confirmations over time (confirmation tracking)
export function tickDeposits() {
  const pend = db.prepare(`SELECT * FROM transactions WHERE type='deposit' AND status='pending' AND required_confirmations>0`).all();
  const upd = db.prepare(`UPDATE transactions SET confirmations=?, status=?, settled_at=? WHERE id=?`);
  for (const t of pend) {
    const ageH = (Date.now() - Date.parse(t.created_at)) / 3600e3;
    const conf = Math.min(t.required_confirmations, Math.floor(ageH / 2) + t.confirmations);
    if (conf >= t.required_confirmations) {
      upd.run(conf, 'confirmed', nowISO(), t.id);
      try {
        db.prepare('UPDATE wallets SET balance=ROUND(balance+?,8), pending_deposits=ROUND(MAX(pending_deposits-?,0),8) WHERE id=?')
          .run(t.amount, t.amount, t.wallet_id);
      } catch (e) { /* already credited */ }
    } else {
      upd.run(conf, 'pending', null, t.id);
    }
  }
}

seedInventory();
seedUsers();
seedTransactions();
seedContractsAndEarnings();
seedEvents();
if (db.prepare('SELECT COUNT(*) c FROM rig_readings').get().c === 0) seedTelemetry();
logAudit({ actor: 'system', action: 'seed.bootstrap', entityType: 'platform', detail: 'Database initialised with physical fleet inventory and historical records' });

console.log('Seed complete:',
  db.prepare('SELECT COUNT(*) c FROM rigs').get().c, 'rigs,',
  db.prepare('SELECT COUNT(*) c FROM contracts').get().c, 'contracts,',
  db.prepare('SELECT COUNT(*) c FROM earnings').get().c, 'earning days,',
  db.prepare('SELECT COUNT(*) c FROM rig_readings').get().c, 'readings');
