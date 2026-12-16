// Wallet & earnings: deposit confirmation tracking, withdrawal approval pipeline status,
// earnings breakdowns, downloadable statements, full transaction history + reconciliation.
import { $, api, loadMe, mountShell, fmtUSD, fmtBTC, fmtNum, esc, pill, dt, timeAgo, lineChart, toast } from './common.js';

const LINKS = [
  { href: '/dashboard.html', label: 'Dashboard', icon: '▦' },
  { href: '/marketplace.html', label: 'Marketplace', icon: '⛏' },
  { href: '/wallet.html', label: 'Wallet & Earnings', icon: '◎' },
];
const user = await loadMe();
if (!user) location.href = '/login.html';
mountShell({ links: LINKS, active: '/wallet.html', user });

$('#main').innerHTML = `
<div class="topbar"><div><h1>Wallet & Earnings</h1><span class="small muted">All balances and records come from the platform ledger.</span></div>
  <div style="display:flex;gap:8px">
    <button id="btnDeposit">Deposit</button><button class="ghost" id="btnWithdraw">Withdraw</button>
    <button class="ghost" id="btnStatement">Download statement (CSV)</button>
  </div></div>
<div class="grid cols-4" id="bal"></div>
<div class="grid cols-2" style="margin-top:14px">
  <div class="card"><h3>Deposits — confirmation tracking</h3><div class="table-wrap" id="dep"></div></div>
  <div class="card"><h3>Withdrawals — approval & processing</h3><div class="table-wrap" id="wd"></div></div>
</div>
<div class="card" style="margin-top:14px"><h3>Earnings breakdown by rental contract</h3><div class="table-wrap" id="earn"></div></div>
<div class="card" style="margin-top:14px"><h3>Transaction history</h3>
  <div class="filters">
    <label>Type<select id="f-type"><option value="">All</option><option>deposit</option><option>withdrawal</option><option>mining_earning</option><option>rental_charge</option></select></label>
    <label>Status<select id="f-status"><option value="">All</option><option>pending</option><option>confirmed</option><option>processing</option><option>approved</option><option>completed</option><option>rejected</option></select></label>
    <label>From<input id="f-from" type="date"></label><label>To<input id="f-to" type="date"></label>
    <label>Search<input id="f-q" placeholder="reference / note"></label>
    <button class="ghost" id="f-go">Apply</button>
  </div>
  <div class="table-wrap" id="tx"></div></div>
<div class="card" style="margin-top:14px"><h3>Ledger reconciliation (your side)</h3><div id="recon"></div></div>`;

async function refresh() {
  const d = await api('/wallet/overview');
  $('#bal').innerHTML = d.wallets.map(w => `
    <div class="card"><h3>${w.currency} balance</h3><div class="kpi mono">${fmtNum(w.balance, w.currency === 'BTC' ? 8 : 2)}</div>
      <div class="kpi-sub">${w.currency === 'BTC' ? fmtUSD(w.usd_value) + ' @ ' + fmtUSD(d.spot) : ''}
      ${w.pending_deposits > 0 ? `<br><span class="warn">+${fmtUSD(w.pending_deposits)} pending deposits</span>` : ''}</div></div>`).join('')
    + `<div class="card"><h3>Portfolio value</h3><div class="kpi">${fmtUSD(d.portfolioUsd)}</div><div class="kpi-sub">all wallets, BTC marked to spot</div></div>`;

  $('#dep').innerHTML = d.deposits.length ? `<table><thead><tr><th>Date</th><th>Amount</th><th>Confirmations</th><th>Status</th></tr></thead><tbody>
    ${d.deposits.slice(0, 12).map(t => `<tr><td class="small">${dt(t.created_at)}</td>
      <td class="mono pos">+${fmtNum(t.amount, t.currency === 'BTC' ? 8 : 2)} ${t.currency}</td>
      <td>${t.required_confirmations ? `<span class="confirm-dots">${Array.from({ length: t.required_confirmations }, (_, i) => `<i class="${i < t.confirmations ? 'on' : ''}"></i>`).join('')}</span> <span class="small muted">${t.confirmations}/${t.required_confirmations}</span>` : '—'}</td>
      <td>${pill(t.status)}</td></tr>`).join('')}</tbody></table>` : '<div class="empty">No deposits yet.</div>';

  const stepOf = s => ({ processing: 1, approved: 2, completed: 3, rejected: 0 }[s] ?? 1);
  $('#wd').innerHTML = d.withdrawals.length ? `<table><thead><tr><th>Date</th><th>Amount</th><th>Pipeline</th><th>Status</th></tr></thead><tbody>
    ${d.withdrawals.slice(0, 12).map(t => {
      const st = stepOf(t.status);
      return `<tr><td class="small">${dt(t.created_at)}</td>
        <td class="mono neg">−${fmtNum(t.amount, t.currency === 'BTC' ? 8 : 2)} ${t.currency}</td>
        <td><div class="progress" style="width:110px"><div style="width:${t.status === 'rejected' ? 100 : st / 3 * 100}%"></div></div>
          <span class="small muted">request → review → payout</span></td>
        <td>${pill(t.status)}</td></tr>`;
    }).join('')}</tbody></table>` : '<div class="empty">No withdrawals yet.</div>';

  $('#earn').innerHTML = d.earningsByContract.length ? `<table><thead><tr><th>Unit</th><th>Hardware</th><th>Period</th><th>BTC mined</th><th>USD value</th></tr></thead><tbody>
    ${d.earningsByContract.map(e => `<tr><td class="mono">${esc(e.tag)}</td><td>${esc(e.model)}</td>
      <td class="small muted">${e.first_day} → ${e.last_day}</td>
      <td class="mono">${fmtBTC(e.btc)}</td><td class="mono">${fmtUSD(e.usd)}</td></tr>`).join('')}</tbody></table>`
    : '<div class="empty">No earnings yet — rent hardware in the marketplace to start mining.</div>';

  const q = new URLSearchParams();
  for (const [id, k] of [['#f-type', 'type'], ['#f-status', 'status'], ['#f-from', 'from'], ['#f-to', 'to'], ['#f-q', 'q']]) {
    if ($(id).value) q.set(k, $(id).value);
  }
  const txs = await api('/dashboard/activity?' + q);
  $('#tx').innerHTML = `<table><thead><tr><th>Date</th><th>Type</th><th>Reference</th><th>Amount</th><th>Status</th><th>Note</th></tr></thead><tbody>
    ${txs.transactions.map(t => `<tr><td class="small">${dt(t.created_at)}</td><td>${esc(t.type.replace('_', ' '))}</td>
      <td class="mono small">${esc(t.reference || '')}</td>
      <td class="mono ${t.direction === 'credit' ? 'pos' : 'neg'}">${t.direction === 'credit' ? '+' : '−'}${fmtNum(t.amount, t.currency === 'BTC' ? 8 : 2)} ${t.currency}</td>
      <td>${pill(t.status)}</td><td class="small muted">${esc(t.note || '')}</td></tr>`).join('') || '<tr><td colspan="6" class="empty">No matching transactions</td></tr>'}</tbody></table>`;

  const rec = await api('/wallet/reconciliation');
  $('#recon').innerHTML = `
    <p class="small">Mining-ledger days recorded: <b>${rec.ledgers.length}</b> · payout transactions: <b>${rec.payouts.length}</b> ·
    unmatched payouts: <b class="${rec.unmatched ? 'warn' : 'pos'}">${rec.unmatched}</b></p>
    <table><thead><tr><th>Payout</th><th>Amount (BTC)</th><th>Matched ledger day</th><th>State</th></tr></thead><tbody>
    ${rec.payouts.slice(0, 15).map(p => `<tr><td class="mono small">${esc(p.reference)}</td><td class="mono">${fmtBTC(p.amount)}</td>
      <td>${p.matched_ledger_date || '—'}</td><td>${p.state === 'matched' ? '<span class="pill green">Matched</span>' : '<span class="pill yellow">Unmatched</span>'}</td></tr>`).join('')}
    </tbody></table>`;
}

$('#f-go').addEventListener('click', refresh);
$('#btnStatement').addEventListener('click', () => { window.open('/api/wallet/statement.csv', '_blank'); });

$('#btnDeposit').addEventListener('click', () => formModal('Deposit USD', ['amount'], async b => {
  await api('/wallet/deposit', { method: 'POST', body: { amount: Number(b.amount) } });
  toast('Deposit initiated — awaiting confirmations'); refresh();
}));
$('#btnWithdraw').addEventListener('click', () => formModal('Withdraw', ['currency', 'amount', 'address'], async b => {
  const r = await api('/wallet/withdraw', { method: 'POST', body: { currency: b.currency, amount: Number(b.amount), address: b.address } });
  toast(`Withdrawal #${r.id} queued for approval (fee ${r.fee})`); refresh();
}));

function formModal(title, fields, onSubmit) {
  const bg = document.createElement('div');
  bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal"><h2>${title}</h2><form id="mf" style="display:flex;flex-direction:column;gap:10px">
    ${fields.map(f => f === 'currency'
      ? `<label class="small muted">Currency</label><select name="currency"><option>USD</option><option>BTC</option></select>`
      : `<label class="small muted">${f}</label><input name="${f}" ${f === 'amount' ? 'type="number" step="0.01" required' : 'required'}>`).join('')}
    <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:8px">
      <button type="button" class="ghost" id="cx">Cancel</button><button type="submit">Submit</button></div></form></div>`;
  document.body.appendChild(bg);
  bg.querySelector('#cx').onclick = () => bg.remove();
  bg.addEventListener('click', e => { if (e.target === bg) bg.remove(); });
  bg.querySelector('#mf').addEventListener('submit', async e => {
    e.preventDefault();
    const b = Object.fromEntries(new FormData(e.target));
    try { await onSubmit(b); bg.remove(); } catch (err) { toast(err.message, true); }
  });
}

await refresh();
setInterval(refresh, 30_000);
