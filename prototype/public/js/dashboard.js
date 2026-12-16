// Customer dashboard — every figure is fetched from backend records.
import { $, api, loadMe, mountShell, fmtUSD, fmtBTC, fmtNum, esc, pill, simTag, timeAgo, dt, lineChart, barChart, toast } from './common.js';

const LINKS = [
  { href: '/dashboard.html', label: 'Dashboard', icon: '▦' },
  { href: '/marketplace.html', label: 'Marketplace', icon: '⛏' },
  { href: '/wallet.html', label: 'Wallet & Earnings', icon: '◎' },
];

const user = await loadMe();
if (!user) location.href = '/login.html';
mountShell({ links: LINKS, active: '/dashboard.html', user });

const main = $('#main');
main.innerHTML = `<div class="topbar">
  <div><h1>Welcome back, ${esc(user.name.split(' ')[0])}</h1>
  <span class="spot"><span class="dot-live"></span> live fleet data · figures sourced from platform records</span></div>
  <div class="spot" id="spot"></div></div>
<div class="grid cols-4" id="kpis"></div>
<div class="grid cols-2" style="margin-top:14px">
  <div class="card"><h3>Realized earnings — last 90 days (USD)</h3><div id="earnChart"></div></div>
  <div class="card"><h3>Mining uptime — contracted fleet, last 30 days (%)</h3><div id="upChart"></div></div>
</div>
<div class="grid cols-2" style="margin-top:14px">
  <div class="card"><h3>Active mining capacity</h3><div id="capBox"></div></div>
  <div class="card"><h3>Alerts & notifications <span id="unreadBadge"></span></h3><div id="alerts" style="max-height:320px;overflow-y:auto"></div></div>
</div>
<div class="card" style="margin-top:14px"><h3>Your rigs — live status</h3><div class="table-wrap" id="rigTable"></div></div>
<div class="card" style="margin-top:14px"><h3>Recent transactions</h3><div class="table-wrap" id="txTable"></div></div>`;

async function refresh() {
  const d = await api('/dashboard/summary');
  $('#spot').innerHTML = `BTC spot <b class="mono">${fmtUSD(d.spot)}</b> · ${d.telemetryMode === 'simulated' ? '<span class="sim-tag">Simulated telemetry</span>' : '<span class="pill green">Collector telemetry</span>'}`;

  $('#kpis').innerHTML = `
    <div class="card"><h3>Portfolio value</h3><div class="kpi">${fmtUSD(d.portfolioUsd)}</div>
      <div class="kpi-sub">${d.wallets.map(w => `${fmtNum(w.balance, w.currency === 'BTC' ? 8 : 2)} ${w.currency}`).join(' · ')}</div></div>
    <div class="card"><h3>Active hashrate</h3><div class="kpi">${fmtNum(d.capacity.measuredThs)} TH/s</div>
      <div class="kpi-sub">measured · nominal ${fmtNum(d.capacity.nominalThs)} TH/s across ${d.capacity.rigs} unit(s)</div></div>
    <div class="card"><h3>Realized earnings</h3><div class="kpi">${fmtUSD(d.earnings.last30dUsd)}</div>
      <div class="kpi-sub">last 30 days · lifetime ${fmtBTC(d.earnings.lifetimeBtc)}</div></div>
    <div class="card"><h3>Fleet uptime</h3><div class="kpi">${fmtNum(d.uptime.avgUptimePct)}%</div>
      <div class="kpi-sub">30-day average · today ${fmtUSD(d.earnings.todayUsd)}</div></div>`;

  lineChart($('#earnChart'), d.earnings.series.map(s => ({ x: s.date.slice(5), y: s.usd })), { color: '#f7931a', formatY: v => '$' + Math.round(v) });
  barChart($('#upChart'), d.uptime.daily.map(s => ({ x: s.date, y: s.uptime_pct })), { color: '#4f8cff', formatY: v => v.toFixed(1) + '%' });

  const pctCap = d.capacity.nominalThs ? (d.capacity.measuredThs / d.capacity.nominalThs * 100) : 0;
  $('#capBox').innerHTML = `
    <div style="display:flex;gap:20px;align-items:center;flex-wrap:wrap">
      <div id="capGauge"></div>
      <div style="flex:1;min-width:200px">
        <div class="small muted">Measured vs contracted (nominal) hashrate</div>
        <div class="progress" style="margin:8px 0"><div style="width:${Math.min(100, pctCap).toFixed(1)}%"></div></div>
        <div class="mono small">${fmtNum(d.capacity.measuredThs)} / ${fmtNum(d.capacity.nominalThs)} TH/s</div>
        <div class="kpi-sub">${d.contracts.filter(c => c.status === 'active').length} active contract(s) of ${d.contracts.length} total</div>
      </div>
    </div>`;
  import('./common.js').then(m => m.gauge($('#capGauge'), pctCap, { label: 'of nominal' }));

  $('#unreadBadge').innerHTML = d.unread ? `<span class="pill yellow">${d.unread} new</span>` : '';
  $('#alerts').innerHTML = d.alerts.length ? d.alerts.map(a => `
    <div style="padding:8px 0;border-bottom:1px solid rgba(36,48,76,.5)">
      <span class="pill ${a.severity === 'warning' ? 'yellow' : a.kind === 'transaction' ? 'blue' : 'gray'}">${esc(a.kind)}</span>
      <b style="margin-left:8px">${esc(a.title)}</b>
      <div class="small muted">${esc(a.body || '')} · ${timeAgo(a.created_at)}</div>
    </div>`).join('') : '<div class="empty">No notifications</div>';
  if (d.unread) api('/notifications/read', { method: 'POST' }).catch(() => {});

  $('#rigTable').innerHTML = d.rigStatus.length ? `<table><thead><tr>
      <th>Unit</th><th>Model</th><th>Status</th><th>Live hashrate</th><th>Temp</th><th>Reading</th><th>Source</th><th></th></tr></thead>
      <tbody>${d.rigStatus.map(r => `<tr>
        <td class="mono">${esc(r.tag)}</td><td>${esc(r.model)}</td><td>${pill(r.status)}</td>
        <td class="mono">${r.hashrate_ths != null ? fmtNum(r.hashrate_ths) + ' TH/s' : '—'}</td>
        <td class="mono ${r.temperature_c > 80 ? 'neg' : ''}">${r.temperature_c != null ? r.temperature_c + '°C' : '—'}</td>
        <td class="small muted">${timeAgo(r.read_at)}</td><td>${simTag(r.source)}</td>
        <td><a href="/miner.html?id=${r.id}">Details →</a></td></tr>`).join('')}</tbody></table>`
    : '<div class="empty">You have no active rentals yet — <a href="/marketplace.html">browse the marketplace</a>.</div>';

  $('#txTable').innerHTML = `<table><thead><tr><th>Date</th><th>Type</th><th>Reference</th><th>Amount</th><th>Status</th><th>Settled</th></tr></thead>
    <tbody>${d.recentTx.map(t => `<tr>
      <td class="small">${dt(t.created_at)}</td><td>${esc(t.type.replace('_', ' '))}</td>
      <td class="mono small">${esc(t.reference || '')}</td>
      <td class="mono ${t.direction === 'credit' ? 'pos' : 'neg'}">${t.direction === 'credit' ? '+' : '−'}${fmtNum(t.amount, t.currency === 'BTC' ? 8 : 2)} ${t.currency}</td>
      <td>${pill(t.status)}</td><td class="small muted">${t.settled_at ? timeAgo(t.settled_at) : '—'}</td></tr>`).join('')}</tbody></table>`;
}

await refresh();
setInterval(refresh, 60_000); // telemetry ticks server-side each minute
