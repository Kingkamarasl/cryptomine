// Professional miner detail experience: live telemetry, pool status, earnings history,
// maintenance & fault timeline. Simulated readings are visibly labelled.
import { $, api, loadMe, mountShell, fmtUSD, fmtBTC, fmtNum, esc, pill, simTag, timeAgo, dt, lineChart, gauge, toast } from './common.js';

const LINKS = [
  { href: '/dashboard.html', label: 'Dashboard', icon: '▦' },
  { href: '/marketplace.html', label: 'Marketplace', icon: '⛏' },
  { href: '/wallet.html', label: 'Wallet & Earnings', icon: '◎' },
];
const user = await loadMe();
if (!user) location.href = '/login.html';
mountShell({ links: LINKS, active: '', user });

const rigId = Number(new URLSearchParams(location.search).get('id') || 0);
const main = $('#main');
main.innerHTML = '<div class="empty">Loading unit…</div>';

let range = '24h';

async function render() {
  const [detail, telem, earnings, events] = await Promise.all([
    api(`/marketplace/detail/${rigId}`),
    api(`/miners/${rigId}/telemetry?range=${range}`),
    api(`/miners/${rigId}/earnings`),
    api(`/miners/${rigId}/events`),
  ]);
  const r = detail.rig;
  const l = telem.latest;
  const pct = r.nominal_hashrate_ths ? (l.hashrate_ths / r.nominal_hashrate_ths * 100) : 0;

  main.innerHTML = `
  <div class="topbar"><div>
    <a href="/marketplace.html">← Marketplace</a>
    <h1 style="margin-top:6px">${esc(r.manufacturer)} ${esc(r.model)} <span class="mono muted" style="font-size:1rem">#${esc(r.tag)}</span></h1>
    <span class="spot"><span class="dot-live"></span> ${esc(r.facility_name)}, ${esc(r.location)} · rack ${esc(r.rack_position)} · IP ${esc(r.ip_address)}</span>
  </div><div>${pill(r.status)} ${telem.simulated ? '<span class="sim-tag">Simulated telemetry</span>' : '<span class="pill green">Collector telemetry</span>'}</div></div>

  <img class="photo" src="${r.model_photo}" alt="${esc(r.model)} hardware photograph" style="max-height:280px;object-fit:cover;margin-bottom:14px">

  <div class="grid cols-4">
    <div class="card stat"><h3>Live hashrate</h3><b class="mono">${fmtNum(l?.hashrate_ths)} TH/s</b>
      <div class="kpi-sub">${timeAgo(l?.read_at)} · ${fmtNum(pct, 1)}% of nominal ${fmtNum(r.nominal_hashrate_ths)} TH/s</div></div>
    <div class="card stat"><h3>Hotspot temp</h3><b class="mono ${l?.temperature_c > 80 ? 'neg' : ''}">${l?.temperature_c ?? '—'}°C</b>
      <div class="kpi-sub">throttle threshold 88°C</div></div>
    <div class="card stat"><h3>Fan speed</h3><b class="mono">${l?.fan_speed_pct ?? '—'}%</b>
      <div class="kpi-sub">PWM auto-curve</div></div>
    <div class="card stat"><h3>Power draw</h3><b class="mono">${fmtNum(l?.power_watts, 0)} W</b>
      <div class="kpi-sub">spec ${fmtNum(r.spec_power_watts, 0)} W · ${fmtNum(r.efficiency_j_per_gh, 1)} J/TH</div></div>
  </div>

  <div class="grid cols-3" style="margin-top:14px">
    <div class="card" style="grid-column:span 2">
      <div style="display:flex;justify-content:space-between;align-items:center">
        <h3>Hashrate — ${range}</h3>
        <div class="tabs" style="border:0;margin:0">
          ${['1h', '24h', '7d'].map(x => `<button class="${x === range ? 'active' : ''}" onclick="setRange('${x}')">${x}</button>`).join('')}
        </div>
      </div>
      <div id="hrChart"></div>
      <div class="grid cols-3" style="margin-top:10px">
        <div><h3>Temperature</h3><div id="tChart"></div></div>
        <div><h3>Fan speed</h3><div id="fChart"></div></div>
        <div><h3>Power (W)</h3><div id="pChart"></div></div>
      </div>
    </div>
    <div class="card">
      <h3>Performance vs spec</h3>
      <div style="display:flex;justify-content:center" id="gaugeBox"></div>
      <hr class="sep">
      <h3>Pool connection</h3>
      <div class="specrow" style="display:flex;justify-content:space-between;font-size:.88rem;padding:4px 0"><span class="muted">Pool</span><b>${esc(r.pool_name)}</b></div>
      <div class="specrow" style="display:flex;justify-content:space-between;font-size:.88rem;padding:4px 0"><span class="muted">Endpoint</span><span class="mono small">${esc(detail.rig.pool_url)}</span></div>
      <div class="specrow" style="display:flex;justify-content:space-between;font-size:.88rem;padding:4px 0"><span class="muted">Connected</span><b class="${l?.pool_connected ? 'pos' : 'neg'}">${l?.pool_connected ? 'Yes — connected' : 'No — disconnected'}</b></div>
      <div class="specrow" style="display:flex;justify-content:space-between;font-size:.88rem;padding:4px 0"><span class="muted">Rejected shares</span><b class="mono">${l ? l.rejected_share_pct + '%' : '—'}</b></div>
      <div class="specrow" style="display:flex;justify-content:space-between;font-size:.88rem;padding:4px 0"><span class="muted">Uptime (${range})</span><b class="mono">${fmtNum(telem.aggregate.avgUptime)}%</b></div>
      <div class="specrow" style="display:flex;justify-content:space-between;font-size:.88rem;padding:4px 0"><span class="muted">Firmware</span><span class="mono small">${esc(r.firmware)}</span></div>
      <div class="specrow" style="display:flex;justify-content:space-between;font-size:.88rem;padding:4px 0"><span class="muted">Serial</span><span class="mono small">${esc(r.serial)}</span></div>
      <div class="small muted" style="margin-top:8px">Reading sources in window: ${telem.sources.map(s => s === 'simulated' ? '<span class="sim-tag">simulated</span>' : `<span class="pill green">${s}</span>`).join(' ')}</div>
    </div>
  </div>

  <div class="grid cols-2" style="margin-top:14px">
    <div class="card"><h3>Earnings history (this unit)</h3>
      ${earnings.length ? `<div id="eChart"></div><table style="margin-top:8px"><thead><tr><th>Date</th><th>Coin</th><th>Mined</th><th>BTC eq.</th><th>USD</th></tr></thead>
        <tbody>${earnings.slice(0, 14).map(e => `<tr><td>${e.date}</td><td>${esc(e.coin)}</td><td class="mono">${fmtNum(e.amount_coin, 6)}</td>
          <td class="mono">${fmtBTC(e.btc_value)}</td><td class="mono">${fmtUSD(e.usd_value)}</td></tr>`).join('')}</tbody></table>`
      : '<div class="empty">No earnings recorded for this unit yet.</div>'}
    </div>
    <div class="card"><h3>Maintenance & fault history</h3>
      ${events.length ? `<ul class="timeline">${events.map(e => `
        <li class="${e.severity === 'critical' ? 'crit' : e.severity === 'warning' ? 'warn' : 'ok'}">
          <b>${esc(e.title)}</b> <span class="pill ${e.kind === 'fault' ? 'red' : e.kind === 'maintenance' || e.kind === 'repair' ? 'yellow' : 'gray'}">${esc(e.kind)}</span>
          <div class="small muted">${dt(e.occurred_at)} · ${esc(e.technician || '')}</div>
          <div class="small">${esc(e.detail || '')}</div>
          <div class="small ${e.resolved_at ? 'pos' : 'warn'}">${e.resolved_at ? 'Resolved ' + dt(e.resolved_at) : 'OPEN ISSUE'}</div>
        </li>`).join('')}</ul>` : '<div class="empty">No logged events.</div>'}
    </div>
  </div>

  <div class="card" style="margin-top:14px"><h3>Facility context</h3>
    <div style="display:flex;gap:16px;flex-wrap:wrap;align-items:center">
      <img src="${r.facility_photo}" alt="${esc(r.facility_name)} facility photograph" style="width:280px;border-radius:10px;border:1px solid var(--line)">
      <div class="small">
        <b>${esc(r.facility_name)}</b> — ${esc(r.location)}, ${esc(r.country)}<br>
        Power: ${esc(r.power_source)} · PUE ${r.avg_pue}<br>
        Commissioned ${dt(r.purchase_date + 'T00:00')} · ${detail.history.length} rental contract(s) on record<br>
        <span class="muted">${esc(r.commissioning_note || '')}</span>
      </div>
    </div>
  </div>`;

  const xs = telem.series.map(s => ({ x: s.read_at.slice(11, 16), y: s.hashrate_ths }));
  lineChart($('#hrChart'), xs, { color: '#f7931a', h: 190, formatY: v => fmtNum(v) + ' TH/s' });
  lineChart($('#tChart'), telem.series.map(s => ({ x: s.read_at.slice(11, 16), y: s.temperature_c })), { color: '#ff5d6c', h: 110, fill: false });
  lineChart($('#fChart'), telem.series.map(s => ({ x: s.read_at.slice(11, 16), y: s.fan_speed_pct })), { color: '#4f8cff', h: 110, fill: false });
  lineChart($('#pChart'), telem.series.map(s => ({ x: s.read_at.slice(11, 16), y: s.power_watts })), { color: '#2ecc8f', h: 110, fill: false });
  gauge($('#gaugeBox'), pct, { label: 'of nominal' });
  if (earnings.length) lineChart($('#eChart'), [...earnings].reverse().map(e => ({ x: e.date.slice(5), y: e.usd_value })), { color: '#f7931a', h: 120, formatY: v => '$' + Math.round(v) });
}

window.setRange = x => { range = x; render(); };
await render();
setInterval(render, 60_000);
