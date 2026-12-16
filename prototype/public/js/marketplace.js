// Hardware-backed marketplace — listings come only from rigs that physically exist
// in the fleet inventory and are marked listed_for_rent. Specs & measured hashrate
// are pulled from model records + telemetry history; projections are labelled estimates.
import { $, $$, api, loadMe, mountShell, fmtUSD, fmtNum, esc, pill, simTag, toast } from './common.js';

const LINKS = [
  { href: '/dashboard.html', label: 'Dashboard', icon: '▦' },
  { href: '/marketplace.html', label: 'Marketplace', icon: '⛏' },
  { href: '/wallet.html', label: 'Wallet & Earnings', icon: '◎' },
];
const user = await loadMe();
if (!user) location.href = '/login.html';
mountShell({ links: LINKS, active: '/marketplace.html', user });

$('#main').innerHTML = `
<div class="topbar"><div><h1>Hashrate Marketplace</h1>
  <span class="small muted">Every listing is a specific physical unit in our fleet. No virtual capacity.</span></div></div>
<div class="card filters" id="filters"></div>
<div class="grid cols-3" id="listings"></div>`;

let state = {};

async function render() {
  const data = await api('/marketplace/listings?' + new URLSearchParams(state));
  const { listings, models, facilities } = data;

  $('#filters').innerHTML = `
    <label>Hardware model<select id="f-model"><option value="">All models</option>
      ${models.map(m => `<option value="${m.slug}" ${state.model === m.slug ? 'selected' : ''}>${esc(m.manufacturer)} ${esc(m.model)} (${fmtNum(m.nominal_hashrate_ths, 0)} TH/s)</option>`).join('')}</select></label>
    <label>Facility<select id="f-facility"><option value="">All facilities</option>
      ${facilities.map(f => `<option value="${f.id}" ${state.facility == f.id ? 'selected' : ''}>${esc(f.name)}</option>`).join('')}</select></label>
    <label>Algorithm<select id="f-algo"><option value="">All</option>
      ${[...new Set(models.map(m => m.algorithm))].map(a => `<option ${state.algorithm === a ? 'selected' : ''}>${a}</option>`).join('')}</select></label>
    <label>Max price/day<input id="f-price" type="number" min="0" placeholder="USD" value="${state.maxPrice || ''}"></label>
    <label>Sort<select id="f-sort">
      <option value="" ${!state.sort ? 'selected' : ''}>Best performers</option>
      <option value="price_asc" ${state.sort === 'price_asc' ? 'selected' : ''}>Price ↑</option>
      <option value="price_desc" ${state.sort === 'price_desc' ? 'selected' : ''}>Price ↓</option>
      <option value="hashrate" ${state.sort === 'hashrate' ? 'selected' : ''}>Hashrate ↓</option></select></label>
    <button class="ghost" id="f-clear">Reset</button>
    <span class="pill gray" style="align-self:center">${listings.length} unit(s) available now</span>`;

  const bind = (id, key) => { const el = $(id); if (el) el.addEventListener('change', () => { state[key] = el.value || undefined; render(); }); };
  bind('#f-model', 'model'); bind('#f-facility', 'facility'); bind('#f-algo', 'algorithm');
  bind('#f-price', 'maxPrice'); bind('#f-sort', 'sort');
  $('#f-clear').addEventListener('click', () => { state = {}; render(); });

  $('#listings').innerHTML = listings.length ? listings.map(l => `
    <div class="card listing">
      <img class="photo" src="${l.model_photo}" alt="${esc(l.model)} unit photograph" loading="lazy">
      <div style="display:flex;justify-content:space-between;align-items:start;gap:8px">
        <div><b>${esc(l.manufacturer)} ${esc(l.model)}</b>
          <div class="mono small muted">${esc(l.tag)} · ${esc(l.facility_name)}</div></div>
        ${pill(l.status)}
      </div>
      <div style="margin-top:10px">
        <div class="specrow"><span class="muted">Spec hashrate</span><b class="mono">${fmtNum(l.nominal_hashrate_ths)} TH/s</b></div>
        <div class="specrow"><span class="muted">Measured 24h avg</span><b class="mono">${l.measured_ths_24h != null ? fmtNum(l.measured_ths_24h) + ' TH/s' : '—'} ${simTag('simulated')}</b></div>
        <div class="specrow"><span class="muted">Power / efficiency</span><b class="mono">${fmtNum(l.power_watts, 0)} W · ${fmtNum(l.efficiency_j_per_gh, 1)} J/TH</b></div>
        <div class="specrow"><span class="muted">Uptime 30d</span><b class="mono">${l.uptime_30d != null ? fmtNum(l.uptime_30d) + '%' : '—'}</b></div>
        <div class="specrow"><span class="muted">Rental history</span><b>${l.prior_contracts} contract(s) · avg ${fmtUSD(l.historical_rate)}/day</b></div>
      </div>
      <div style="display:flex;justify-content:space-between;align-items:center;margin-top:12px">
        <div><span class="price">${fmtUSD(l.price)}</span><span class="small muted">/day</span></div>
        <div style="display:flex;gap:8px">
          <button class="ghost" onclick="location.href='/miner.html?id=${l.rig_id}'">Live telemetry</button>
          <button onclick="openRent(${l.rig_id}, '${esc(l.tag)}', ${l.price})">Rent</button>
        </div>
      </div>
    </div>`).join('') : '<div class="empty card">No units match these filters right now.</div>';
}

window.openRent = async function (rigId, tag, price) {
  const est = await api(`/marketplace/estimate/${rigId}`);
  const bg = document.createElement('div');
  bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal">
    <h2>Rent ${esc(tag)}</h2>
    <p class="small muted">$${fmtNum(price)} per day. The unit is reserved exclusively for you for the chosen term.</p>
    <div class="filters" style="margin-bottom:6px"><label>Contract duration
      <select id="dur">${(est.days || []).filter(d => [30, 60, 90, 180, 365].includes(d.days)).map(d => `<option value="${d.days}">${d.days} days — ${fmtUSD(d.projected_usd)} est. output</option>`).join('')}</select></label></div>
    <div class="card" style="background:var(--bg2)">
      <span class="est-tag">Estimate</span> <b>Projected output by term</b>
      <table style="margin-top:8px"><thead><tr><th>Term</th><th>BTC (est.)</th><th>USD (est.)</th><th>Power (kWh)</th></tr></thead>
      <tbody>${(est.days || []).map(d => `<tr><td>${d.days}d</td><td class="mono">${d.projected_btc}</td><td class="mono">${fmtUSD(d.projected_usd)}</td><td class="mono">${fmtNum(d.est_power_kwh, 0)}</td></tr>`).join('')}</tbody></table>
      <p class="small muted" style="margin-bottom:0">${esc(est.disclaimer || '')}<br><i>Basis: ${esc(est.basis || '')}</i></p>
    </div>
    <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:16px">
      <button class="ghost" id="cancel">Cancel</button>
      <button id="confirm">Confirm rental</button>
    </div></div>`;
  document.body.appendChild(bg);
  bg.querySelector('#cancel').onclick = () => bg.remove();
  bg.addEventListener('click', e => { if (e.target === bg) bg.remove(); });
  bg.querySelector('#confirm').onclick = async () => {
    try {
      const dur = Number(bg.querySelector('#dur').value);
      const r = await api('/marketplace/rent', { method: 'POST', body: { rigId, durationDays: dur } });
      toast(`Rented! Contract #${r.contractId} — total ${fmtUSD(r.total)}`);
      bg.remove(); render();
    } catch (e) { toast(e.message, true); }
  };
};

await render();
