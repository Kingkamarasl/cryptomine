// /cpanel administration — organized into the nine requested sections with filters,
// record detail views and bulk operations. Data comes from /api/admin endpoints.
import { $, $$, api, loadMe, mountShell, fmtUSD, fmtBTC, fmtNum, esc, pill, simTag, timeAgo, dt, lineChart, barChart, toast } from './common.js';

const user = await loadMe();
if (!user) location.href = '/login.html';
if (user.role !== 'admin') { $('#main') || document.body.insertAdjacentHTML('afterbegin', '<div class="main">Admin access required.</div>'); throw new Error('not admin'); }

const SECTIONS = [
  ['overview', 'Overview & analytics', '◈'],
  ['customers', 'Customers & accounts', '👥'],
  ['facilities', 'Facilities & mining rigs', '⚙'],
  ['inventory', 'Miner products & inventory', '⛏'],
  ['transactions', 'Deposits & withdrawals', '⇄'],
  ['reconciliation', 'Financial reconciliation', '≡'],
  ['kyc', 'KYC & compliance', '✓'],
  ['settings', 'Platform configuration', '⚙'],
  ['security', 'Security & audit logs', '🛡'],
];
mountShell({
  links: [], active: '', user,
  extra: `<div class="sect">Administration</div>` +
    SECTIONS.map(([id, label, icon]) => `<a href="#${id}" data-sec="${id}" class="${id === 'overview' ? 'active' : ''}">${icon} ${label}<span class="n" id="cnt-${id}" style="display:none"></span></a>`).join('')
});

const main = $('#main');
window.addEventListener('hashchange', route);

async function badge(id, path, fn) {
  try { const d = await api(path); const n = fn(d); if (n) { const el = $(`#cnt-${id}`); el.textContent = n; el.style.display = ''; } } catch {}
}
badge('transactions', '/admin/transactions?status=processing', d => d.filter(t => t.type === 'withdrawal').length);
badge('kyc', '/admin/kyc?status=pending', d => d.length);

function crumb(title, sub = '') { return `<div class="topbar"><div><h1>${title}</h1><span class="small muted">${sub}</span></div><div class="spot"><span class="dot-live"></span> live records</div></div>`; }

async function route() {
  const sec = (location.hash || '#overview').slice(1);
  $$('.nav a[data-sec]').forEach(a => a.classList.toggle('active', a.dataset.sec === sec));
  ({ overview, customers, facilities, inventory, transactions, reconciliation, kyc, settings, security }[sec] || overview)();
}

// ---------------- Overview & analytics ----------------
async function overview() {
  main.innerHTML = crumb('Overview & analytics', 'platform-wide figures computed from records') + '<div id="ov">Loading…</div>';
  const d = await api('/admin/overview');
  $('#ov').innerHTML = `
  <div class="grid cols-4">
    <div class="card"><h3>Revenue (lifetime)</h3><div class="kpi">${fmtUSD(d.kpis.revenueLifetimeUsd)}</div><div class="kpi-sub">${fmtUSD(d.kpis.revenue30dUsd)} last 30 days</div></div>
    <div class="card"><h3>Fleet hashrate</h3><div class="kpi">${fmtNum(d.kpis.fleetHashrateThs, 0)} TH/s</div><div class="kpi-sub">${d.kpis.miningRigs}/${d.kpis.fleetRigs} rigs mining · draw ${fmtNum(d.powerDrawKw, 0)} kW</div></div>
    <div class="card"><h3>BTC mined (30d)</h3><div class="kpi">${fmtNum(d.kpis.minedBtc30d, 4)} BTC</div><div class="kpi-sub">≈ ${fmtUSD(d.kpis.minedBtc30d * d.kpis.btcSpot)} at spot ${fmtUSD(d.kpis.btcSpot)}</div></div>
    <div class="card"><h3>Customers</h3><div class="kpi">${d.kpis.customers}</div><div class="kpi-sub">${d.kpis.activeContracts} active contracts · ${d.kpis.listedRigs} listed units</div></div>
  </div>
  <div class="grid cols-2" style="margin-top:14px">
    <div class="card"><h3>Rental revenue — 90 days</h3><div id="revCh"></div></div>
    <div class="card"><h3>Mining output value — 90 days (USD)</h3><div id="mineCh"></div></div>
  </div>
  <div class="grid cols-2" style="margin-top:14px">
    <div class="card"><h3>Action queue</h3>
      <table><tbody>
        <tr><td>Withdrawals awaiting review</td><td style="text-align:right"><a href="#transactions">${d.kpis.pendingWithdrawals}</a></td></tr>
        <tr><td>Deposits awaiting confirmations</td><td style="text-align:right"><a href="#transactions">${d.kpis.pendingDeposits}</a></td></tr>
        <tr><td>KYC applications pending</td><td style="text-align:right"><a href="#kyc">${d.kpis.pendingKyc}</a></td></tr>
        <tr><td>Open rig faults / maintenance flags</td><td style="text-align:right"><a href="#facilities">${await api('/admin/rigs?status=fault').then(r => r.length + '/maintenance count excluded')}</a></td></tr>
      </tbody></table></div>
    <div class="card"><h3>Facility utilization</h3>
      <table><thead><tr><th>Facility</th><th>Rigs</th><th>Nominal TH/s</th><th>Contracted kW</th><th>Utilization</th></tr></thead><tbody>
      ${d.facilityRows.map(f => `<tr><td>${esc(f.name)}</td><td>${f.rigs} (${f.mining} mining)</td><td class="mono">${fmtNum(f.nominal_ths, 0)}</td><td class="mono">${fmtNum(f.contracted_power_kw, 0)}</td>
        <td><div class="progress" style="width:90px"><div style="width:${Math.min(100, f.nominal_ths ? (f.mining / Math.max(1, f.rigs)) * 100 : 0)}%"></div></div></td></tr>`).join('')}
      </tbody></table></div>
  </div>`;
  lineChart($('#revCh'), d.revenueSeries.map(s => ({ x: s.d.slice(5), y: s.usd })), { color: '#4f8cff', formatY: v => '$' + Math.round(v) });
  barChart($('#mineCh'), d.minedSeries.map(s => ({ x: s.d, y: s.usd })), { color: '#f7931a', formatY: v => '$' + Math.round(v) });
}

// ---------------- Customers ----------------
async function customers(presetId) {
  main.innerHTML = crumb('Customers & accounts', 'filter, inspect and act on customer records in bulk') + `
  <div class="card filters" id="cf"></div><div id="bulk"></div><div class="card table-wrap" id="ct"></div>`;
  const st = customers.st ||= {};
  $('#cf').innerHTML = `
    <label>Search<input id="c-q" placeholder="name or email" value="${esc(st.q || '')}"></label>
    <label>Status<select id="c-status"><option value="">All</option><option>active</option><option>suspended</option><option>closed</option></select></label>
    <label>KYC<select id="c-kyc"><option value="">All</option><option>verified</option><option>pending</option><option>unverified</option><option>rejected</option></select></label>
    <label>Sort<select id="c-sort"><option value="created_desc">Newest</option><option value="value">Portfolio ↓</option><option value="name">Name</option></select></label>
    <button id="c-go">Apply</button>`;
  if (st.status) $('#c-status').value = st.status; if (st.kyc) $('#c-kyc').value = st.kyc; if (st.sort) $('#c-sort').value = st.sort;
  $('#c-go').onclick = () => { customers.st = { q: $('#c-q').value, status: $('#c-status').value, kyc: $('#c-kyc').value, sort: $('#c-sort').value }; customers(); };

  const rows = await api('/admin/customers?' + new URLSearchParams(customers.st));
  const sel = new Set();
  $('#ct').innerHTML = `<table><thead><tr><th class="checkbox-cell"><input type="checkbox" id="selall"></th>
    <th>Name</th><th>Email</th><th>Role</th><th>Status</th><th>KYC</th><th>Portfolio</th><th>Contracts</th><th>Joined</th><th></th></tr></thead>
    <tbody>${rows.map(u => `<tr><td class="checkbox-cell"><input type="checkbox" data-id="${u.id}" ${sel.has(u.id) ? 'checked' : ''}></td>
      <td><b>${esc(u.name)}</b></td><td class="small">${esc(u.email)}</td>
      <td>${u.role === 'admin' ? '<span class="pill blue">admin</span>' : '<span class="pill gray">customer</span>'}</td>
      <td>${pill(u.status)}</td><td>${pill(u.kyc_status)}</td>
      <td class="mono">${fmtUSD(u.portfolio_usd)}</td><td class="mono">${u.contracts}</td>
      <td class="small muted">${dt(u.created_at).slice(0, 10)}</td>
      <td><a href="#" onclick="event.preventDefault();customerDetail(${u.id})">Details</a></td></tr>`).join('')}</tbody></table>`;

  const syncBulk = () => {
    $('#bulk').innerHTML = sel.size ? `<div class="bulk-bar"><b>${sel.size} selected</b>
      <button class="ok-btn" onclick="bulkUsers('active')">Activate</button>
      <button class="warn-btn" onclick="bulkUsers('suspended')">Suspend</button>
      <button class="ghost" onclick="bulkNotify()">Send notification…</button>
      <button class="ghost" onclick="document.querySelectorAll('#ct input[type=checkbox]').forEach(c=>c.checked=false)">Clear</button></div>` : '';
  };
  window.bulkUsers = async status => {
    await api('/admin/customers/bulk/status', { method: 'POST', body: { ids: [...sel], status } });
    toast(`${sel.size} account(s) → ${status}`); sel.clear(); customers();
  };
  window.bulkNotify = () => {
    const bg = document.createElement('div'); bg.className = 'modal-bg';
    bg.innerHTML = `<div class="modal"><h2>Notify ${sel.size} account(s)</h2>
      <form id="nf" style="display:flex;flex-direction:column;gap:10px">
      <label class="small muted">Title</label><input name="title" required>
      <label class="small muted">Message</label><textarea name="body" rows="3"></textarea>
      <div style="display:flex;justify-content:flex-end;gap:10px"><button type="button" class="ghost" onclick="this.closest('.modal-bg').remove()">Cancel</button><button>Send</button></div></form></div>`;
    document.body.appendChild(bg);
    bg.querySelector('#nf').onsubmit = async e => {
      e.preventDefault();
      const b = Object.fromEntries(new FormData(e.target));
      await api('/admin/customers/bulk/notify', { method: 'POST', body: { ids: [...sel], ...b } });
      toast('Notifications sent'); bg.remove(); sel.clear(); customers();
    };
  };
  $('#selall').onchange = e => {
    $$('#ct input[type=checkbox]').forEach(c => { c.checked = e.target.checked; e.target.checked ? sel.add(Number(c.dataset.id)) : sel.delete(Number(c.dataset.id)); });
    syncBulk();
  };
  $$('#ct input[type=checkbox]').forEach(c => c.onchange = () => c.checked ? sel.add(Number(c.dataset.id)) : sel.delete(Number(c.dataset.id)) || syncBulk(), c.addEventListener('change', syncBulk));
  if (presetId) customerDetail(presetId);
}

window.customerDetail = async id => {
  const d = await api(`/admin/customers/${id}`);
  const bg = document.createElement('div'); bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal" style="width:min(860px,96vw)">
    <h2>${esc(d.user.name)} <span class="pill ${d.user.status === 'active' ? 'green' : 'red'}">${d.user.status}</span> ${pill(d.user.kyc_status)}</h2>
    <p class="small muted">${esc(d.user.email)} · joined ${dt(d.user.created_at)}</p>
    <div class="detail-grid">
      <div class="card"><h3>Wallets</h3>${d.wallets.map(w => `<div class="specrow" style="display:flex;justify-content:space-between;padding:3px 0;font-size:.85rem"><span>${w.currency}</span><b class="mono">${fmtNum(w.balance, w.currency === 'BTC' ? 8 : 2)}</b></div>`).join('')}</div>
      <div class="card"><h3>Reconciliation variance</h3>${d.reconciliation.map(r => `<div class="specrow" style="display:flex;justify-content:space-between;padding:3px 0;font-size:.85rem"><span>${r.currency}</span><b class="mono ${Math.abs(r.variance) > 0.01 ? 'neg' : 'pos'}">${fmtNum(r.variance, 6)}</b></div>`).join('')}</div>
      <div class="card"><h3>KYC history</h3>${d.kyc.length ? d.kyc.map(k => `<div class="small" style="padding:3px 0">${esc(k.document_type)} · ${esc(k.country)} · ${pill(k.status)} <span class="muted">${dt(k.submitted_at)}</span></div>`).join('') : '<span class="small muted">No submissions</span>'}</div>
    </div>
    <h3 style="margin-top:14px">Contracts</h3>
    <table><thead><tr><th>Rig</th><th>Model</th><th>Term</th><th>Rate/day</th><th>Total</th><th>Status</th></tr></thead><tbody>
    ${d.contracts.map(c => `<tr><td class="mono">${esc(c.tag)}</td><td>${esc(c.model)}</td><td class="small">${c.start_date}→${c.end_date}</td><td class="mono">${fmtUSD(c.rate_per_day)}</td><td class="mono">${fmtUSD(c.total_value)}</td><td>${pill(c.status)}</td></tr>`).join('') || '<tr><td colspan="6" class="muted small">None</td></tr>'}</tbody></table>
    <h3 style="margin-top:14px">Recent transactions</h3>
    <table><thead><tr><th>Date</th><th>Type</th><th>Amount</th><th>Status</th><th>Reference</th></tr></thead><tbody>
    ${d.txns.slice(0, 12).map(t => `<tr><td class="small">${dt(t.created_at)}</td><td>${esc(t.type)}</td>
      <td class="mono ${t.direction === 'credit' ? 'pos' : 'neg'}">${t.direction === 'credit' ? '+' : '−'}${fmtNum(t.amount, t.currency === 'BTC' ? 8 : 2)} ${t.currency}</td>
      <td>${pill(t.status)}</td><td class="mono small">${esc(t.reference || '')}</td></tr>`).join('')}</tbody></table>
    <div style="text-align:right;margin-top:14px"><button class="ghost" onclick="this.closest('.modal-bg').remove()">Close</button></div>
  </div>`;
  document.body.appendChild(bg);
  bg.addEventListener('click', e => { if (e.target === bg) bg.remove(); });
};

// ---------------- Facilities & rigs ----------------
async function facilities() {
  main.innerHTML = crumb('Facilities & mining rigs', 'the physical fleet — every rig is an asset record') + `
  <div class="grid cols-3" id="facCards"></div>
  <div class="card filters" id="rf"></div><div id="rbulk"></div><div class="card table-wrap" id="rigs"></div>`;
  const facs = await api('/admin/facilities');
  $('#facCards').innerHTML = facs.map(f => `
    <div class="card"><img class="photo" src="${f.photo}" alt="${esc(f.name)} facility photograph" style="aspect-ratio:16/8;margin-bottom:10px">
      <b>${esc(f.name)}</b> ${pill(f.status)}
      <div class="small muted">${esc(f.location)}, ${esc(f.country)} · ${esc(f.power_source)} · PUE ${f.avg_pue}</div>
      <div class="detail-grid" style="margin-top:10px;grid-template-columns:repeat(3,1fr)">
        <div><h3>Rigs</h3><b>${f.rigs}</b></div><div><h3>Mining</h3><b class="pos">${f.mining}</b></div><div><h3>Issues</h3><b class="${f.issues ? 'neg' : ''}">${f.issues}</b></div>
      </div>
      <div class="small muted" style="margin-top:8px">Contracted power: ${fmtNum(f.contracted_power_kw, 0)} kW</div>
    </div>`).join('');

  const st = facilities.st ||= {};
  const models = await api('/admin/models');
  $('#rf').innerHTML = `
    <label>Facility<select id="r-fac"><option value="">All</option>${facs.map(f => `<option value="${f.id}">${esc(f.name)}</option>`).join('')}</select></label>
    <label>Model<select id="r-model"><option value="">All</option>${models.map(m => `<option value="${m.id}">${esc(m.model)}</option>`).join('')}</select></label>
    <label>Status<select id="r-status"><option value="">All</option><option>mining</option><option>idle</option><option>maintenance</option><option>fault</option><option>offline</option></select></label>
    <label>Listed<select id="r-listed"><option value="">All</option><option value="1">Listed</option><option value="0">Unlisted</option></select></label>
    <label>Tag/serial<input id="r-q" placeholder="RIG-..."></label>
    <button id="r-go">Apply</button><button class="ghost" id="r-new">+ Add rig</button>`;
  for (const [id, k] of [['#r-fac', 'facility'], ['#r-model', 'model'], ['#r-status', 'status'], ['#r-listed', 'listed'], ['#r-q', 'q']]) if (st[k]) $(id).value = st[k];
  $('#r-go').onclick = () => { facilities.st = Object.fromEntries(['facility', 'model', 'status', 'listed', 'q'].map(k => [k, ({ '#r-fac': '#r-fac', '#r-model': '#r-model', '#r-status': '#r-status', '#r-listed': '#r-listed', '#r-q': '#r-q' })['#' + 'r-' + k.slice(1)] && $(({ facility: '#r-fac', model: '#r-model', status: '#r-status', listed: '#r-listed', q: '#r-q' })[k]).value].filter(([, v]) => v)); facilities(); };
  $('#r-new').onclick = addRigModal;

  const rigs = await api('/admin/rigs?' + new URLSearchParams(st));
  const sel = new Set();
  $('#rigs').innerHTML = `<table><thead><tr><th class="checkbox-cell"><input type="checkbox" id="rsel"></th>
    <th>Tag</th><th>Model</th><th>Facility</th><th>Status</th><th>Live TH/s</th><th>Temp</th><th>Source</th><th>$/day</th><th>Listed</th><th>Active rentals</th><th></th></tr></thead><tbody>
    ${rigs.map(r => `<tr><td class="checkbox-cell"><input type="checkbox" data-id="${r.id}"></td>
      <td class="mono"><b>${esc(r.tag)}</b><div class="small muted">${esc(r.serial)}</div></td>
      <td>${esc(r.model)}</td><td class="small">${esc(r.facility_name)}</td><td>${pill(r.status)}</td>
      <td class="mono">${r.live_ths != null ? fmtNum(r.live_ths) : '—'}</td>
      <td class="mono ${r.live_temp > 80 ? 'neg' : ''}">${r.live_temp ?? '—'}°C</td><td>${simTag(r.live_source)}</td>
      <td class="mono">${fmtUSD(r.rental_price_per_day)}</td><td>${r.listed_for_rent ? '<span class="pill green">Yes</span>' : '<span class="pill gray">No</span>'}</td>
      <td>${r.active_contracts}</td>
      <td><a href="/miner.html?id=${r.id}" target="_blank">Telemetry</a> · <a href="#" onclick="event.preventDefault();rigDetail(${r.id})">Edit</a></td></tr>`).join('')}</tbody></table>`;

  const syncBulk = () => {
    $('#rbulk').innerHTML = sel.size ? `<div class="bulk-bar"><b>${sel.size} rig(s) selected</b>
      <select id="bstat"><option value="mining">→ mining</option><option value="maintenance">→ maintenance</option><option value="fault">→ fault</option><option value="offline">→ offline</option></select>
      <button class="ghost" onclick="bulkRig('set_status',{status:document.getElementById('bstat').value})">Set status</button>
      <button class="ghost" onclick="bulkRig('list')">List for rent</button>
      <button class="ghost" onclick="bulkRig('unlist')">Unlist</button>
      <input id="bpct" type="number" value="-5" style="width:70px"><button class="ghost" onclick="bulkRig('price_pct',{pct:Number(document.getElementById('bpct').value)})">% price adj</button>
      <button class="ghost" onclick="bulkRig('recalc')">Recalc prices from specs</button></div>` : '';
  };
  window.bulkRig = async (action, vals = {}) => {
    await api('/admin/rigs/bulk', { method: 'POST', body: { ids: [...sel], action, ...vals } });
    toast(`Bulk "${action}" applied to ${sel.size} rig(s)`); sel.clear(); facilities();
  };
  $('#rsel').onchange = e => { $$('#rigs input[type=checkbox]').forEach(c => { c.checked = e.target.checked; c.checked ? sel.add(Number(c.dataset.id)) : sel.delete(Number(c.dataset.id)); }); syncBulk(); };
  $$('#rigs input[type=checkbox]').forEach(c => c.addEventListener('change', () => { c.checked ? sel.add(Number(c.dataset.id)) : sel.delete(Number(c.dataset.id)); syncBulk(); }));
}

function addRigModal() {
  const bg = document.createElement('div'); bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal"><h2>Add physical rig</h2>
    <form id="af" style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
      <label class="small muted">Asset tag<input name="tag" placeholder="RIG-YYB-017" required></label>
      <label class="small muted">Serial<input name="serial" required></label>
      <label class="small muted">Facility<select name="facility_id" id="af-fac"></select></label>
      <label class="small muted">Model<select name="model_id" id="af-mod"></select></label>
      <label class="small muted">Purchase date<input name="purchase_date" type="date"></label>
      <label class="small muted">Pool name<input name="pool_name"></label>
      <label class="small muted">Rack position<input name="rack_position" placeholder="B-14U"></label>
      <div style="grid-column:span 2;display:flex;justify-content:flex-end;gap:10px"><button type="button" class="ghost" onclick="this.closest('.modal-bg').remove()">Cancel</button><button>Register rig</button></div>
    </form></div>`;
  document.body.appendChild(bg);
  Promise.all([api('/admin/facilities'), api('/admin/models')]).then(([fs, ms]) => {
    bg.querySelector('#af-fac').innerHTML = fs.map(f => `<option value="${f.id}">${esc(f.name)}</option>`).join('');
    bg.querySelector('#af-mod').innerHTML = ms.map(m => `<option value="${m.id}">${esc(m.manufacturer)} ${esc(m.model)}</option>`).join('');
  });
  bg.querySelector('#af').onsubmit = async e => {
    e.preventDefault();
    try { await api('/admin/rigs', { method: 'POST', body: Object.fromEntries(new FormData(e.target)) }); toast('Rig registered'); bg.remove(); facilities(); }
    catch (err) { toast(err.message, true); }
  };
}

window.rigDetail = async id => {
  const d = await api(`/admin/rigs/${id}`);
  const r = d.rig;
  const bg = document.createElement('div'); bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal" style="width:min(820px,96vw)"><h2 class="mono">${esc(r.tag)} <span class="pill ${r.status === 'mining' ? 'green' : r.status === 'fault' ? 'red' : 'yellow'}">${r.status}</span></h2>
    <p class="small muted">${esc(r.model)} · ${esc(r.facility_name)} · serial ${esc(r.serial)} · firmware ${esc(r.firmware)}</p>
    <form id="ef" class="filters">
      <label>Status<select name="status">${['mining', 'idle', 'maintenance', 'fault', 'offline'].map(s => `<option ${s === r.status ? 'selected' : ''}>${s}</option>`).join('')}</select></label>
      <label>Listed<select name="listed_for_rent"><option value="${r.listed_for_rent ? 1 : 0}" >${r.listed_for_rent ? 'Listed' : 'Not listed'}</option><option value="${r.listed_for_rent ? 0 : 1}">${r.listed_for_rent ? 'Unlist' : 'List'}</option></select></label>
      <label>Price/day<input name="rental_price_per_day" type="number" step="0.01" value="${r.rental_price_per_day}"></label>
      <label>Commissioning note<input name="commissioning_note" value="${esc(r.commissioning_note || '')}"></label>
      <button>Save</button></form>
    <div class="detail-grid">
      <div class="card"><h3>Latest readings</h3><table><tbody>
        ${d.readings.slice(0, 6).map(x => `<tr><td class="small muted">${timeAgo(x.read_at)}</td><td class="mono">${fmtNum(x.hashrate_ths)} TH/s</td><td>${x.temperature_c}°C</td><td>${simTag(x.source)}</td></tr>`).join('')}
      </tbody></table></div>
      <div class="card"><h3>Contracts</h3><table><tbody>${d.contracts.slice(0, 6).map(c => `<tr><td class="small">${esc(c.customer)}</td><td class="small">${c.start_date}→${c.end_date}</td><td>${pill(c.status)}</td></tr>`).join('') || '<tr><td class="muted small">None</td></tr>'}</tbody></table></div>
      <div class="card"><h3>Events</h3><ul class="small" style="padding-left:16px;margin:0">${d.events.slice(0, 6).map(e => `<li>${esc(e.title)} <span class="muted">${dt(e.occurred_at)}</span>${e.resolved_at ? '' : ' <span class="pill red">open</span>'}</li>`).join('') || '<li class="muted">None</li>'}</ul></div>
    </div>
    <h3 style="margin-top:14px">Log event</h3>
    <form id="evf" class="filters">
      <label>Kind<select name="kind"><option>maintenance</option><option>fault</option><option>repair</option><option>firmware</option><option>power</option><option>note</option></select></label>
      <label>Severity<select name="severity"><option>info</option><option>warning</option><option>critical</option></select></label>
      <label style="flex:1">Title<input name="title" required style="width:100%"></label>
      <button>Add event</button></form>
    <div style="text-align:right"><button class="ghost" onclick="this.closest('.modal-bg').remove()">Close</button></div></div>`;
  document.body.appendChild(bg);
  bg.querySelector('#ef').onsubmit = async e => {
    e.preventDefault();
    await api(`/admin/rigs/${id}`, { method: 'PUT', body: Object.fromEntries(new FormData(e.target)) });
    toast('Rig updated'); bg.remove(); facilities();
  };
  bg.querySelector('#evf').onsubmit = async e => {
    e.preventDefault();
    await api(`/admin/rigs/${id}/events`, { method: 'POST', body: Object.fromEntries(new FormData(e.target)) });
    toast('Event logged'); bg.remove(); rigDetail(id);
  };
  bg.addEventListener('click', e => { if (e.target === bg) bg.remove(); });
};

// ---------------- Miner products & marketplace inventory ----------------
async function inventory() {
  main.innerHTML = crumb('Miner products & marketplace inventory', 'hardware catalogue — specs drive pricing; listings must match owned units') + `
  <div class="grid cols-2" id="mcards"></div>
  <div class="card" style="margin-top:14px"><h3>Inventory coverage</h3><div id="cov"></div></div>`;
  const models = await api('/admin/models');
  $('#mcards').innerHTML = models.map(m => `
    <div class="card"><div style="display:flex;gap:14px;align-items:start">
      <img src="${m.photo}" alt="${esc(m.model)} hardware photograph" style="width:180px;border-radius:10px;border:1px solid var(--line)">
      <div style="flex:1"><b>${esc(m.manufacturer)} ${esc(m.model)}</b> <span class="pill blue">${esc(m.algorithm)}</span>
        <div class="small muted">Released ${m.release_year} · mines ${esc(m.coin)}</div>
        <div class="detail-grid" style="grid-template-columns:repeat(2,1fr);margin-top:8px">
          <div><h3>Nominal</h3><b class="mono">${fmtNum(m.nominal_hashrate_ths)} TH/s ±${m.hashrate_tolerance_pct}%</b></div>
          <div><h3>Measured avg 7d</h3><b class="mono">${m.measured_avg_ths != null ? fmtNum(m.measured_avg_ths) + ' TH/s' : '—'} ${simTag('simulated')}</b></div>
          <div><h3>Power</h3><b class="mono">${fmtNum(m.power_watts, 0)} W</b></div>
          <div><h3>Efficiency</h3><b class="mono">${fmtNum(m.efficiency_j_per_gh, 1)} J/TH</b></div>
          <div><h3>Owned</h3><b>${m.owned} unit(s)</b></div>
          <div><h3>Listed for rent</h3><b class="${m.listed == m.owned ? 'warn' : 'pos'}">${m.listed}</b></div>
        </div>
        <button class="ghost" style="margin-top:10px" onclick="editModel(${m.id})">Edit product spec</button>
      </div></div></div>`).join('');
  $('#cov').innerHTML = `<table><thead><tr><th>Model</th><th>Spec sheet</th><th>Owned units</th><th>Marketplace listings</th><th>Coverage</th></tr></thead><tbody>
    ${models.map(m => `<tr><td>${esc(m.manufacturer)} ${esc(m.model)}</td><td class="small mono">${fmtNum(m.nominal_hashrate_ths)} TH/s · ${fmtNum(m.power_watts, 0)} W · ${fmtNum(m.efficiency_j_per_gh, 1)} J/TH</td>
      <td>${m.owned}</td><td>${m.listed}</td><td><div class="progress" style="width:120px"><div style="width:${m.owned ? (m.listed / m.owned * 100) : 0}%"></div></div></td></tr>`).join('')}</tbody></table>
    <p class="small muted">Capacity guarantee: total listed hashrate can never exceed owned physical units — listings are generated per-rig, not pooled.</p>`;
  window.editModel = id => {
    const m = models.find(x => x.id === id);
    const bg = document.createElement('div'); bg.className = 'modal-bg';
    bg.innerHTML = `<div class="modal"><h2>Edit ${esc(m.model)}</h2><form id="mf" style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
      ${[['nominal_hashrate_ths', 'Nominal TH/s'], ['power_watts', 'Power W'], ['efficiency_j_per_gh', 'J/TH'], ['hashrate_tolerance_pct', 'Tolerance %']].map(([k, l]) => `<label class="small muted">${l}<input name="${k}" type="number" step="0.01" value="${m[k]}"></label>`).join('')}
      <label class="small muted">Description<textarea name="description" rows="3">${esc(m.description || '')}</textarea></label>
      <div style="grid-column:span 2;display:flex;justify-content:flex-end;gap:10px"><button type="button" class="ghost" onclick="this.closest('.modal-bg').remove()">Cancel</button><button>Save</button></div></form></div>`;
    document.body.appendChild(bg);
    bg.querySelector('#mf').onsubmit = async e => {
      e.preventDefault();
      await api(`/admin/models/${id}`, { method: 'PUT', body: { ...Object.fromEntries(new FormData(e.target)) } });
      toast('Product updated'); bg.remove(); inventory();
    };
  };
}

// ---------------- Deposits & withdrawals ----------------
async function transactions() {
  main.innerHTML = crumb('Deposits & withdrawals', 'review pipeline — approve, reject or complete in bulk') + `
  <div class="card filters" id="tf"></div><div id="tbulk"></div><div class="card table-wrap" id="ttbl"></div>`;
  const st = transactions.st ||= { status: 'processing' };
  $('#tf').innerHTML = `
    <label>Type<select id="t-type"><option value="">All</option><option>deposit</option><option>withdrawal</option><option>mining_earning</option><option>rental_charge</option></select></label>
    <label>Status<select id="t-status"><option value="">All</option><option>pending</option><option>processing</option><option>approved</option><option>completed</option><option>rejected</option><option>confirmed</option></select></label>
    <label>Currency<select id="t-cur"><option value="">All</option><option>USD</option><option>BTC</option></select></label>
    <label>From<input id="t-from" type="date"><label>To<input id="t-to" type="date"></label></label>
    <label>Search<input id="t-q" placeholder="reference, user, address"></label>
    <button id="t-go">Apply</button>`;
  for (const [id, k] of [['#t-type', 'type'], ['#t-status', 'status'], ['#t-cur', 'currency'], ['#t-from', 'from'], ['#t-to', 'to'], ['#t-q', 'q']]) if (st[k]) $(id).value = st[k];
  $('#t-go').onclick = () => { transactions.st = { type: $('#t-type').value, status: $('#t-status').value, currency: $('#t-cur').value, from: $('#t-from').value, to: $('#t-to').value, q: $('#t-q').value }; transactions(); };

  const rows = await api('/admin/transactions?' + new URLSearchParams(Object.fromEntries(Object.entries(st).filter(([, v]) => v))));
  const sel = new Set();
  $('#ttbl').innerHTML = `<table><thead><tr><th class="checkbox-cell"><input type="checkbox" id="tsel"></th>
    <th>User</th><th>Type</th><th>Amount</th><th>Status</th><th>Confirmations</th><th>Reference</th><th>Created</th><th>Note</th></tr></thead><tbody>
    ${rows.map(t => `<tr><td class="checkbox-cell"><input type="checkbox" data-id="${t.id}" ${['withdrawal'].includes(t.type) || t.status === 'pending' ? '' : 'disabled'}></td>
      <td><b>${esc(t.name)}</b><div class="small muted">${esc(t.email)} · KYC ${esc(t.kyc_status)}</div></td>
      <td>${esc(t.type.replace('_', ' '))}</td>
      <td class="mono ${t.direction === 'credit' ? 'pos' : 'neg'}">${t.direction === 'credit' ? '+' : '−'}${fmtNum(t.amount, t.currency === 'BTC' ? 8 : 2)} ${t.currency}</td>
      <td>${pill(t.status)}</td>
      <td>${t.required_confirmations ? `<span class="confirm-dots">${Array.from({ length: t.required_confirmations }, (_, i) => `<i class="${i < t.confirmations ? 'on' : ''}"></i>`).join('')}</span> <span class="small mono">${t.confirmations}/${t.required_confirmations}</span>` : '—'}</td>
      <td class="mono small">${esc(t.reference || '')}</td><td class="small muted">${dt(t.created_at)}</td>
      <td class="small muted">${esc(t.note || '')}</td></tr>`).join('') || '<tr><td colspan="9" class="empty">No matching transactions</td></tr>'}</tbody></table>`;

  const syncBulk = () => {
    $('#tbulk').innerHTML = sel.size ? `<div class="bulk-bar"><b>${sel.size} transaction(s) selected</b>
      <button class="ok-btn" onclick="bulkTx('approve')">Approve</button>
      <button class="warn-btn" onclick="bulkTx('reject')">Reject & refund</button>
      <button class="ghost" onclick="bulkTx('mark_completed')">Mark completed</button>
      <input id="txn" placeholder="reason/note" style="flex:1"></div>` : '';
  };
  window.bulkTx = async action => {
    await api('/admin/transactions/bulk', { method: 'POST', body: { ids: [...sel], action, note: $('#txn')?.value || '' } });
    toast(`"${action}" applied`); sel.clear(); transactions();
  };
  $('#tsel').onchange = e => { $$('#ttbl input[type=checkbox]:not([disabled])').forEach(c => { c.checked = e.target.checked; c.checked ? sel.add(Number(c.dataset.id)) : sel.delete(Number(c.dataset.id)); }); syncBulk(); };
  $$('#ttbl input[type=checkbox]').forEach(c => c.addEventListener('change', () => { c.checked ? sel.add(Number(c.dataset.id)) : sel.delete(Number(c.dataset.id)); syncBulk(); }));
}

// ---------------- Reconciliation ----------------
async function reconciliation() {
  main.innerHTML = crumb('Financial reconciliation', 'wallet balances vs transaction ledger vs mining earnings') + '<div id="rc">Loading…</div>';
  const d = await api('/admin/reconciliation');
  $('#rc').innerHTML = `
  <div class="grid cols-4">
    <div class="card"><h3>Contract bookings</h3><div class="kpi">${fmtUSD(d.totals.contract_bookings)}</div><div class="kpi-sub">paid ${fmtUSD(d.totals.contract_paid)}</div></div>
    <div class="card"><h3>Rental charges posted</h3><div class="kpi">${fmtUSD(d.totals.rental_charges)}</div><div class="kpi-sub">completed debit transactions</div></div>
    <div class="card"><h3>Deposits in / Withdrawals out</h3><div class="kpi mono" style="font-size:1.2rem">${fmtUSD(d.totals.deposits_in)} / ${fmtUSD(d.totals.withdrawals_out)}</div><div class="kpi-sub">settled only</div></div>
    <div class="card"><h3>Earnings ledger (USD)</h3><div class="kpi">${fmtUSD(d.totals.earnings_usd_ledger)}</div><div class="kpi-sub">generated ${dt(d.generatedAt)}</div></div>
  </div>
  <div class="card" style="margin-top:14px"><h3>Wallet ↔ ledger variance by user</h3>
    <table><thead><tr><th>User</th><th>Currency</th><th>Wallet balance</th><th>Ledger net</th><th>Pending deposits</th><th>Variance</th><th>State</th></tr></thead><tbody>
    ${d.rows.map(r => `<tr><td>${esc(r.user)}</td><td>${r.currency}</td><td class="mono">${fmtNum(r.balance, r.currency === 'BTC' ? 8 : 2)}</td>
      <td class="mono">${fmtNum(r.ledger_net, r.currency === 'BTC' ? 8 : 2)}</td><td class="mono">${fmtNum(r.pending_deposits, 2)}</td>
      <td class="mono ${Math.abs(r.variance) > 0.01 ? 'neg' : 'pos'}">${fmtNum(r.variance, r.currency === 'BTC' ? 8 : 2)}</td>
      <td>${Math.abs(r.variance) > 0.01 ? '<span class="pill red">Investigate</span>' : '<span class="pill green">Balanced</span>'}</td></tr>`).join('')}</tbody></table></div>
  <div class="card" style="margin-top:14px"><h3>Unmatched mining payouts</h3>
    ${d.unmatchedPayouts.length ? `<table><thead><tr><th>Ref</th><th>Amount</th><th>Created</th></tr></thead><tbody>${d.unmatchedPayouts.map(p => `<tr><td class="mono">${esc(p.reference)}</td><td class="mono">${fmtBTC(p.amount)}</td><td class="small">${dt(p.created_at)}</td></tr>`).join('')}</tbody></table>` : '<div class="pill green">All payout transactions tie back to the mining earnings ledger ✓</div>'}
  </div>`;
}

// ---------------- KYC ----------------
async function kyc() {
  main.innerHTML = crumb('KYC & compliance', 'identity verification queue with risk flags') + `
  <div class="card filters" id="kf">
    <label>Status<select id="k-status"><option value="pending">Pending</option><option value="">All</option><option>approved</option><option>rejected</option></select></label>
    <label>Risk<select id="k-risk"><option value="">All</option><option>low</option><option>medium</option><option>high</option></select></label>
    <button id="k-go">Apply</button></div>
  <div class="card table-wrap" id="ktbl"></div>`;
  const st = kyc.st ||= { status: 'pending' };
  if (st.risk) $('#k-risk').value = st.risk;
  $('#k-go').onclick = () => { kyc.st = { status: $('#k-status').value, risk: $('#k-risk').value }; kyc(); };
  const rows = await api('/admin/kyc?' + new URLSearchParams(Object.fromEntries(Object.entries(st).filter(([, v]) => v))));
  $('#ktbl').innerHTML = `<table><thead><tr><th>Applicant</th><th>Document</th><th>Country</th><th>Risk</th><th>Submitted</th><th>Status</th><th>Decision</th></tr></thead><tbody>
    ${rows.map(k => `<tr><td><b>${esc(k.name)}</b><div class="small muted">${esc(k.email)}</div></td>
      <td class="small">${esc(k.document_type)} <span class="mono">${esc(k.document_ref)}</span></td><td>${esc(k.country)}</td>
      <td><span class="pill ${k.risk_level === 'high' ? 'red' : k.risk_level === 'medium' ? 'yellow' : 'gray'}">${k.risk_level}</span></td>
      <td class="small muted">${dt(k.submitted_at)}</td><td>${pill(k.status)}</td>
      <td>${k.status === 'pending' ? `<button class="ok-btn" onclick="kycDecide(${k.id},'approved')">Approve</button>
        <button class="warn-btn" onclick="kycDecide(${k.id},'rejected')">Reject</button>` : `<span class="small muted">${esc(k.reviewer || '')} ${k.reviewed_at ? dt(k.reviewed_at) : ''}</span>`}</td></tr>`).join('') || '<tr><td colspan="7" class="empty">Queue clear ✓</td></tr>'}</tbody></table>`;
  window.kycDecide = async (id, decision) => {
    const notes = decision === 'rejected' ? (prompt('Reason shown to customer:') || 'Documents insufficient') : '';
    await api(`/admin/kyc/${id}/decision`, { method: 'POST', body: { decision, notes } });
    toast(`KYC ${decision}`); kyc();
  };
}

// ---------------- Settings ----------------
async function settings() {
  main.innerHTML = crumb('Platform configuration', 'operational parameters — changes are audit-logged and may trigger repricing') + '<div id="sg">Loading…</div>';
  const rows = await api('/admin/settings');
  const map = Object.fromEntries(rows.map(r => [r.key, r.value]));
  const defs = [
    ['site_name', 'Site name', 'text'], ['telemetry_mode', 'Telemetry mode', ['simulated', 'collector']],
    ['power_cost_usd_kwh', 'Power cost ($/kWh)', 'num'], ['rental_margin_pct', 'Rental margin %', 'num'],
    ['deposit_min_usd', 'Min deposit USD', 'num'], ['withdrawal_min_usd', 'Min withdrawal USD', 'num'],
    ['withdrawal_fee_pct', 'Withdrawal fee %', 'num'], ['btc_required_confirmations', 'Deposit confirmations required', 'num'],
    ['session_timeout_min', 'Session timeout (min)', 'num'], ['two_factor_required', 'Require 2FA for admins', ['true', 'false']],
    ['maintenance_window', 'Maintenance window', 'text'],
  ];
  $('#sg').innerHTML = `<div class="card"><form id="sf" style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
    ${defs.map(([k, label, kind]) => {
      const v = map[k] ?? '';
      const input = Array.isArray(kind)
        ? `<select name="${k}">${kind.map(o => `<option ${String(v) === o ? 'selected' : ''}>${o}</option>`).join('')}</select>`
        : `<input name="${k}" ${kind === 'num' ? 'type="number" step="0.001"' : ''} value="${esc(v)}">`;
      return `<label class="small muted">${label}${input}</label>`;
    }).join('')}
    <div style="grid-column:span 2"><button>Save configuration</button>
    <span class="small muted" style="margin-left:10px">Changing power cost / margin recalculates all rental prices from hardware specs.</span></div></form></div>
    <div class="card" style="margin-top:14px"><h3>Record store</h3><table><tbody>
      ${rows.map(r => `<tr><td class="mono">${esc(r.key)}</td><td class="mono">${esc(r.value)}</td><td class="small muted">${dt(r.updated_at)}</td></tr>`).join('')}</tbody></table></div>`;
  $('#sf').onsubmit = async e => {
    e.preventDefault();
    const r = await api('/admin/settings', { method: 'PUT', body: Object.fromEntries(new FormData(e.target)) });
    toast(`Saved ${r.changes.length} setting(s)${r.changes.some(c => c.startsWith('rental_margin') || c.startsWith('power_cost')) ? ' — prices recalculated' : ''}`);
    settings();
  };
}

// ---------------- Security & audit ----------------
async function security() {
  main.innerHTML = crumb('Security & audit logs', 'who did what, when, from where') + `
  <div class="grid cols-3" id="secTop"></div>
  <div class="card filters" style="margin-top:14px" id="af">
    <label>Actor<input id="a-actor"></label><label>Action contains<input id="a-action" placeholder="e.g. kyc.approved"></label>
    <label>Entity<select id="a-entity"><option value="">All</option><option>user</option><option>transaction</option><option>rig</option><option>kyc</option><option>settings</option><option>contract</option></select></label>
    <label>From<input id="a-from" type="date"><label>To<input id="a-to" type="date"></label></label>
    <button id="a-go">Apply</button></div>
  <div class="card table-wrap" id="atbl"></div>`;
  const s = await api('/admin/security');
  $('#secTop').innerHTML = `
    <div class="card"><h3>Security posture</h3>
      <div class="specrow" style="display:flex;justify-content:space-between;padding:3px 0;font-size:.85rem"><span>2FA required for admins</span><b class="${s.config.two_factor_required === 'true' ? 'pos' : 'warn'}">${s.config.two_factor_required === 'true' ? 'On' : 'OFF'}</b></div>
      <div class="specrow" style="display:flex;justify-content:space-between;padding:3px 0;font-size:.85rem"><span>Session timeout</span><b>${s.config.session_timeout_min} min</b></div>
      <div class="specrow" style="display:flex;justify-content:space-between;padding:3px 0;font-size:.85rem"><span>Telemetry source</span><b>${s.config.telemetry_mode === 'simulated' ? '<span class="sim-tag">Simulated</span>' : 'Collector'}</b></div>
      <div class="specrow" style="display:flex;justify-content:space-between;padding:3px 0;font-size:.85rem"><span>Open rig alerts</span><b class="${s.openAlerts ? 'warn' : 'pos'}">${s.openAlerts}</b></div>
      <div class="specrow" style="display:flex;justify-content:space-between;padding:3px 0;font-size:.85rem"><span>Admin accounts</span><b>${s.admins.length}</b></div></div>
    <div class="card"><h3>Recent logins</h3><table><tbody>${s.recentLogins.slice(0, 8).map(l => `<tr><td class="small">${esc(l.actor_name || l.actor)}</td><td class="small muted">${timeAgo(l.created_at)}</td><td class="mono small">${esc(l.ip || '—')}</td></tr>`).join('')}</tbody></table></div>
    <div class="card"><h3>Most frequent actions</h3><table><tbody>${s.byAction.slice(0, 8).map(a => `<tr><td class="mono small">${esc(a.action)}</td><td style="text-align:right" class="mono">${a.n}</td></tr>`).join('')}</tbody></table></div>`;

  const st = security.st ||= {};
  $('#a-go').onclick = () => { security.st = { actor: $('#a-actor').value, action: $('#a-action').value, entity_type: $('#a-entity').value, from: $('#a-from').value, to: $('#a-to').value }; security(); };
  const logs = await api('/admin/audit?' + new URLSearchParams(Object.fromEntries(Object.entries(st).filter(([, v]) => v))));
  $('#atbl').innerHTML = `<table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Entity</th><th>Detail</th><th>IP</th></tr></thead><tbody>
    ${logs.map(a => `<tr><td class="small muted">${dt(a.created_at)}</td><td>${esc(a.actor_name || a.actor)}</td>
      <td class="mono small">${esc(a.action)}</td><td class="small">${esc(a.entity_type)}#${esc(a.entity_id || '')}</td>
      <td class="small muted">${esc(a.detail || '')}</td><td class="mono small">${esc(a.ip || '')}</td></tr>`).join('')}</tbody></table>`;
}

await route();
