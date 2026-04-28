const API = 'http://localhost:8080';

// ── State ────────────────────────────────────────────────────────────────────
let currentPeriod = '2024-06';
let currentSegment = '';
let tsChart = null;
let tsDefinition = 'v4_canonical';

// ── Boot ─────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  populatePeriodSelects();
  document.getElementById('periodSelect').value = currentPeriod;
  bindEvents();
  loadAll();
});

function populatePeriodSelects() {
  const periods = [];
  for (let y = 2023; y <= 2024; y++) {
    for (let m = 1; m <= 12; m++) {
      periods.push(`${y}-${String(m).padStart(2,'0')}`);
    }
  }
  ['periodSelect', 'panelFrom', 'panelTo'].forEach(id => {
    const el = document.getElementById(id);
    periods.forEach(p => {
      const opt = document.createElement('option');
      opt.value = p; opt.textContent = p;
      el.appendChild(opt);
    });
  });
  document.getElementById('panelFrom').value = '2024-05';
  document.getElementById('panelTo').value = '2024-06';
}

function bindEvents() {
  document.getElementById('refreshBtn').addEventListener('click', loadAll);
  document.getElementById('periodSelect').addEventListener('change', e => {
    currentPeriod = e.target.value; loadAll();
  });
  document.getElementById('segmentSelect').addEventListener('change', e => {
    currentSegment = e.target.value; loadAll();
  });
  document.querySelectorAll('input[name=tsDefinition]').forEach(r => {
    r.addEventListener('change', e => { tsDefinition = e.target.value; loadTimeSeries(); });
  });
  document.getElementById('nlSubmit').addEventListener('click', submitNL);
  document.getElementById('nlInput').addEventListener('keydown', e => {
    if (e.key === 'Enter') submitNL();
  });
  document.getElementById('nlReset').addEventListener('click', resetNL);
  document.getElementById('panelRun').addEventListener('click', runPanel);
}

// ── Load orchestration ────────────────────────────────────────────────────────
async function loadAll() {
  await Promise.all([
    loadHero(),
    loadReconciliation(),
    loadTimeSeries(),
  ]);
  document.getElementById('footerPeriod').textContent = `Period: ${currentPeriod}`;
}

// ── Hero metric ───────────────────────────────────────────────────────────────
async function loadHero() {
  const params = new URLSearchParams({ period: currentPeriod, definition: 'v4_canonical' });
  if (currentSegment) params.set('segment', currentSegment);
  try {
    const data = await apiFetch(`/metric/churn?${params}`);
    document.getElementById('heroNumber').textContent = data.churn_rate_pct;
    document.getElementById('heroSub').textContent =
      `${data.churned_count} customers churned · ${data.active_at_start} active at start`;
    document.getElementById('heroDefinition').textContent =
      `${data.definition_name} · ${data.definition_version}`;
    document.getElementById('statChurned').textContent = data.churned_count;
    document.getElementById('statActive').textContent = data.active_at_start.toLocaleString();
    document.getElementById('statMRR').textContent = formatMoney(data.mrr_churned);
    document.getElementById('statMRRStart').textContent = formatMoney(data.mrr_at_start);
    // Audit trail
    const list = document.getElementById('auditList');
    list.innerHTML = data.calculation_steps
      .map(s => `<li>${escHtml(s)}</li>`).join('');
  } catch(e) {
    document.getElementById('heroNumber').textContent = 'ERR';
    document.getElementById('heroSub').textContent = e.message;
  }
}

// ── Reconciliation ────────────────────────────────────────────────────────────
async function loadReconciliation() {
  const params = new URLSearchParams({ period: currentPeriod });
  if (currentSegment) params.set('segment', currentSegment);
  try {
    const data = await apiFetch(`/metric/reconciliation?${params}`);

    // Cards
    const grid = document.getElementById('reconGrid');
    const defs = [
      { key: 'v1_logo',         label: 'v1',  owner: 'VP Sales / CS',    color: '#9575cd' },
      { key: 'v2_gross_revenue',label: 'v2',  owner: 'Finance / CFO',    color: '#ef9a9a' },
      { key: 'v3_net_revenue',  label: 'v3',  owner: 'Legacy Analyst',   color: '#80cbc4' },
      { key: 'v4_canonical',    label: 'v4',  owner: 'Canonical',        color: '#6c8efb', canonical: true },
    ];
    grid.innerHTML = defs.map(d => {
      const rate = data.summary[d.key] || '—';
      return `
        <div class="recon-card ${d.canonical ? 'canonical' : ''}">
          ${d.canonical ? '<span class="canonical-label">Official</span>' : ''}
          <div class="recon-card-owner">${d.owner}</div>
          <div class="recon-card-name">${friendlyName(d.key)}</div>
          <div class="recon-card-rate" style="color:${d.color}">${rate}</div>
          <div class="recon-card-detail">${d.label}</div>
        </div>`;
    }).join('');

    // Edge case table
    const tbody = document.getElementById('edgeTbody');
    tbody.innerHTML = data.rows.map(r => `
      <tr>
        <td>
          ${r.diverges ? '<span class="diverges-dot" title="Causes divergence"></span>' : ''}
          <strong>${escHtml(r.edge_case.replace(/_/g, ' '))}</strong><br>
          <small style="color:var(--text-muted)">${escHtml(r.description)}</small>
        </td>
        <td class="def-col"><span class="${r.v1_logo === 'counted' ? 'counted' : 'not-counted'}">${r.v1_logo}</span></td>
        <td class="def-col"><span class="${r.v2_gross_revenue === 'counted' ? 'counted' : 'not-counted'}">${r.v2_gross_revenue}</span></td>
        <td class="def-col"><span class="${r.v3_net_revenue === 'counted' ? 'counted' : 'not-counted'}">${r.v3_net_revenue}</span></td>
        <td class="def-col v4-col"><strong>${r.v4_canonical}</strong></td>
      </tr>`).join('');
  } catch(e) {
    document.getElementById('reconGrid').innerHTML = `<div class="loading-msg">Error: ${e.message}</div>`;
  }
}

// ── Time series chart ─────────────────────────────────────────────────────────
async function loadTimeSeries() {
  const params = new URLSearchParams({ definition: tsDefinition, start: '2024-01', end: '2024-12' });
  if (currentSegment) params.set('segment', currentSegment);
  try {
    const data = await apiFetch(`/metric/timeseries?${params}`);
    drawChart(data.periods, data.churn_rates, tsDefinition);
  } catch(e) { /* silently skip chart */ }
}

function drawChart(labels, rates, defKey) {
  const canvas = document.getElementById('tsChart');
  const ctx = canvas.getContext('2d');
  const colors = {
    v4_canonical: '#6c8efb',
    v1_logo: '#9575cd',
    v2_gross_revenue: '#ef9a9a',
    v3_net_revenue: '#80cbc4',
  };
  const color = colors[defKey] || '#6c8efb';

  const container = canvas.parentElement;
  canvas.width = container.offsetWidth;
  canvas.height = container.offsetHeight;
  const W = canvas.width, H = canvas.height;
  const pad = { top: 20, right: 20, bottom: 40, left: 52 };
  const cW = W - pad.left - pad.right;
  const cH = H - pad.top - pad.bottom;

  ctx.clearRect(0, 0, W, H);

  const maxRate = Math.max(...rates, 0.01);
  const steps = labels.length;

  function xPos(i) { return pad.left + (i / (steps - 1)) * cW; }
  function yPos(v) { return pad.top + cH - (v / maxRate) * cH; }

  // Grid lines
  ctx.strokeStyle = '#2e3250';
  ctx.lineWidth = 1;
  [0.25, 0.5, 0.75, 1].forEach(frac => {
    const y = pad.top + cH * (1 - frac);
    ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(W - pad.right, y); ctx.stroke();
    ctx.fillStyle = '#7b82b4';
    ctx.font = '10px Inter, sans-serif';
    ctx.textAlign = 'right';
    ctx.fillText((frac * maxRate * 100).toFixed(1) + '%', pad.left - 6, y + 3);
  });

  // Area fill
  ctx.beginPath();
  ctx.moveTo(xPos(0), yPos(rates[0]));
  rates.forEach((r, i) => { if (i > 0) ctx.lineTo(xPos(i), yPos(r)); });
  ctx.lineTo(xPos(steps - 1), pad.top + cH);
  ctx.lineTo(xPos(0), pad.top + cH);
  ctx.closePath();
  const grad = ctx.createLinearGradient(0, pad.top, 0, pad.top + cH);
  grad.addColorStop(0, color + '55');
  grad.addColorStop(1, color + '00');
  ctx.fillStyle = grad;
  ctx.fill();

  // Line
  ctx.beginPath();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2.5;
  ctx.lineJoin = 'round';
  rates.forEach((r, i) => {
    if (i === 0) ctx.moveTo(xPos(i), yPos(r));
    else ctx.lineTo(xPos(i), yPos(r));
  });
  ctx.stroke();

  // Dots + labels
  rates.forEach((r, i) => {
    ctx.beginPath();
    ctx.arc(xPos(i), yPos(r), 4, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.fillStyle = '#e8eaf6';
    ctx.font = '9px Inter, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(labels[i].slice(5), xPos(i), pad.top + cH + 14);
    // Highlight current period
    if (labels[i] === currentPeriod) {
      ctx.beginPath();
      ctx.arc(xPos(i), yPos(r), 7, 0, Math.PI * 2);
      ctx.strokeStyle = '#fff';
      ctx.lineWidth = 2;
      ctx.stroke();
    }
  });
}

// ── NL Query ──────────────────────────────────────────────────────────────────
async function submitNL() {
  const input = document.getElementById('nlInput');
  const q = input.value.trim();
  if (!q) return;
  const answerEl = document.getElementById('nlAnswer');
  answerEl.classList.remove('hidden', 'refusal');
  answerEl.textContent = 'Thinking…';
  document.getElementById('nlSubmit').disabled = true;
  try {
    const resp = await fetch(`${API}/nl/query`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: q }),
    });
    const data = await resp.json();
    answerEl.textContent = data.answer || data.detail || 'No response.';
    if (data.refused) answerEl.classList.add('refusal');
  } catch(e) {
    answerEl.textContent = `API error: ${e.message}`;
  } finally {
    document.getElementById('nlSubmit').disabled = false;
  }
}

function resetNL() {
  fetch(`${API}/nl/reset`, { method: 'POST' }).catch(() => {});
  document.getElementById('nlAnswer').classList.add('hidden');
  document.getElementById('nlInput').value = '';
}

function setQuestion(el) {
  document.getElementById('nlInput').value = el.textContent;
}

// ── Panel ─────────────────────────────────────────────────────────────────────
async function runPanel() {
  const from = document.getElementById('panelFrom').value;
  const to = document.getElementById('panelTo').value;
  const resultEl = document.getElementById('panelResult');
  resultEl.classList.remove('hidden');
  resultEl.innerHTML = '<div class="panel-summary">Running 3 parallel subagents… (may take 10–20s)</div>';
  document.getElementById('panelRun').disabled = true;
  try {
    const data = await apiFetch(`/panel/explain?period1=${from}&period2=${to}`);
    renderPanel(data);
  } catch(e) {
    resultEl.innerHTML = `<div class="panel-summary">Error: ${escHtml(e.message)}</div>`;
  } finally {
    document.getElementById('panelRun').disabled = false;
  }
}

function renderPanel(data) {
  const el = document.getElementById('panelResult');
  const all = [data.winner, ...data.losing_theories];
  el.innerHTML = `
    <div class="panel-summary">${escHtml(data.summary)}</div>
    <div class="panel-findings">
      ${all.map(f => `
        <div class="finding-card ${f.is_winner ? 'winner' : ''}">
          <div class="finding-header">
            <span class="finding-agent">${f.subagent} subagent</span>
            <span class="confidence-badge confidence-${f.confidence}">${f.confidence}</span>
          </div>
          ${f.is_winner ? '<div class="winner-tag">★ Best explanation</div>' : ''}
          <div class="finding-hypo">${escHtml(f.hypothesis)}</div>
        </div>`).join('')}
    </div>`;
}

// ── Helpers ───────────────────────────────────────────────────────────────────
async function apiFetch(path) {
  const resp = await fetch(API + path);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(err.detail || resp.statusText);
  }
  return resp.json();
}

function formatMoney(n) {
  if (n >= 1_000_000) return '$' + (n / 1_000_000).toFixed(1) + 'M';
  if (n >= 1_000) return '$' + (n / 1_000).toFixed(0) + 'K';
  return '$' + Math.round(n).toLocaleString();
}

function friendlyName(key) {
  return { v1_logo: 'Logo Churn', v2_gross_revenue: 'Gross Revenue Churn',
           v3_net_revenue: 'Net Revenue Churn', v4_canonical: 'Adjusted Logo Churn' }[key] || key;
}

function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}
