// ── Sample Data (replace with live fetch later) ──────────────────────────
const RAW_DATA = [
  { machine:'PM1', type:'M00FA', weight:215, rollNo:3173453, cdAvg:8.20, cd2s:1.020, md2s:null },
  { machine:'PM1', type:'M00FA', weight:215, rollNo:3173454, cdAvg:8.07, cd2s:0.900, md2s:null },
  { machine:'PM1', type:'M00FA', weight:215, rollNo:3173455, cdAvg:8.11, cd2s:0.972, md2s:null },
  { machine:'PM1', type:'M00FA', weight:215, rollNo:3173456, cdAvg:8.27, cd2s:0.945, md2s:null },
  { machine:'PM1', type:'M00FA', weight:215, rollNo:3173457, cdAvg:8.47, cd2s:0.920, md2s:null },
  { machine:'PM1', type:'M00FA', weight:215, rollNo:3173458, cdAvg:8.46, cd2s:0.923, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173459, cdAvg:8.21, cd2s:0.896, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173460, cdAvg:8.37, cd2s:1.070, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173461, cdAvg:8.69, cd2s:1.104, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173462, cdAvg:8.41, cd2s:0.920, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173463, cdAvg:8.30, cd2s:0.947, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173464, cdAvg:8.72, cd2s:0.997, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173465, cdAvg:8.05, cd2s:0.882, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173466, cdAvg:8.18, cd2s:0.830, md2s:null },
  { machine:'PM1', type:'KB0FB', weight:200, rollNo:3173467, cdAvg:8.42, cd2s:0.833, md2s:null },
  { machine:'PM1', type:'KB0FB', weight:200, rollNo:3173468, cdAvg:8.08, cd2s:0.760, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173469, cdAvg:7.99, cd2s:0.891, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173470, cdAvg:8.22, cd2s:0.892, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173471, cdAvg:8.34, cd2s:0.893, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173472, cdAvg:8.35, cd2s:0.986, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:200, rollNo:3173473, cdAvg:8.75, cd2s:1.079, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173474, cdAvg:8.46, cd2s:1.193, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173475, cdAvg:8.38, cd2s:1.221, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173476, cdAvg:8.21, cd2s:1.003, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173477, cdAvg:8.54, cd2s:0.958, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173478, cdAvg:8.19, cd2s:0.982, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173479, cdAvg:8.02, cd2s:1.042, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173480, cdAvg:8.36, cd2s:1.062, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173481, cdAvg:7.95, cd2s:0.992, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173482, cdAvg:8.63, cd2s:1.179, md2s:null },
  { machine:'PM1', type:'KB0FA', weight:180, rollNo:3173483, cdAvg:8.29, cd2s:1.080, md2s:null },
];

// ── Sigma colour helper ───────────────────────────────────────────────────
function sigmaClass(val) {
  if (val === null) return '';
  if (val < 0.95)  return 'val-ok';
  if (val < 1.10)  return 'val-warn';
  return 'val-bad';
}

function cardClass(val) {
  if (val === null) return '';
  if (val < 0.95)  return 'ok';
  if (val < 1.10)  return 'warn';
  return 'bad';
}

// ── Build sidebar sigma table ─────────────────────────────────────────────
function buildSigmaTable() {
  const grouped = {};
  RAW_DATA.forEach(d => {
    const key = `${d.type}|${d.weight}`;
    if (!grouped[key]) grouped[key] = { type: d.type, weight: d.weight, cd2s: [], md2s: [] };
    grouped[key].cd2s.push(d.cd2s);
    if (d.md2s !== null) grouped[key].md2s.push(d.md2s);
  });

  const tbody = document.getElementById('sigma-tbody');
  tbody.innerHTML = '';

  Object.values(grouped).forEach(g => {
    const avgCD = g.cd2s.reduce((a,b) => a+b, 0) / g.cd2s.length;
    const avgMD = g.md2s.length ? g.md2s.reduce((a,b) => a+b, 0) / g.md2s.length : null;

    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td>${g.type}</td>
      <td>${g.weight}</td>
      <td class="${sigmaClass(avgCD)}">${avgCD.toFixed(3)}</td>
      <td class="${sigmaClass(avgMD)}">${avgMD !== null ? avgMD.toFixed(3) : '—'}</td>
    `;
    tbody.appendChild(tr);
  });
}

// ── Build main data table ─────────────────────────────────────────────────
let selectedRow = null;

function buildDataTable() {
  const tbody = document.getElementById('data-tbody');
  tbody.innerHTML = '';

  RAW_DATA.forEach((d, idx) => {
    const tr = document.createElement('tr');
    tr.dataset.idx = idx;
    tr.innerHTML = `
      <td>${d.machine}</td>
      <td>${d.type}</td>
      <td>${d.weight}</td>
      <td>${d.rollNo}</td>
      <td class="highlight-val">${d.cdAvg.toFixed(2)}</td>
      <td class="${sigmaClass(d.cd2s)}">${d.cd2s.toFixed(3)}</td>
      <td>${d.md2s !== null ? d.md2s.toFixed(3) : '—'}</td>
    `;
    tr.addEventListener('click', () => openDetail(idx, tr));
    tbody.appendChild(tr);
  });
}

// ── Detail Panel ──────────────────────────────────────────────────────────
function openDetail(idx, tr) {
  if (selectedRow) selectedRow.classList.remove('selected');
  selectedRow = tr;
  tr.classList.add('selected');

  const d = RAW_DATA[idx];
  const panel = document.getElementById('detail-panel');
  panel.classList.remove('hidden');

  document.getElementById('detail-title').textContent =
    `原紙號碼 ${d.rollNo}`;

  const grid = document.getElementById('detail-grid');
  grid.innerHTML = `
    <div class="detail-card">
      <div class="label">紙機</div>
      <div class="value">${d.machine}</div>
    </div>
    <div class="detail-card">
      <div class="label">紙別 / 基重</div>
      <div class="value" style="font-size:15px">${d.type}<span class="unit">/ ${d.weight}g</span></div>
    </div>
    <div class="detail-card accent">
      <div class="label">CD向平均值</div>
      <div class="value">${d.cdAvg.toFixed(2)}<span class="unit">%</span></div>
    </div>
    <div class="detail-card ${cardClass(d.cd2s)}">
      <div class="label">CD向水分 2σ</div>
      <div class="value">${d.cd2s.toFixed(3)}</div>
    </div>
    <div class="detail-card">
      <div class="label">MD向水分 2σ</div>
      <div class="value">${d.md2s !== null ? d.md2s.toFixed(3) : '—'}</div>
    </div>
    <div class="detail-card">
      <div class="label">原紙號碼</div>
      <div class="value" style="font-size:14px">${d.rollNo}</div>
    </div>
  `;

  drawBarChart(d);
}

function closeDetail() {
  document.getElementById('detail-panel').classList.add('hidden');
  if (selectedRow) { selectedRow.classList.remove('selected'); selectedRow = null; }
}

// ── Simple bar chart (no external lib) ───────────────────────────────────
function drawBarChart(d) {
  const canvas = document.getElementById('bar-chart');
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);

  // Simulate CD moisture profile across width (7 zones, fake data around cdAvg)
  const zones = ['Left', 'CL', 'C-L', 'Center', 'C-R', 'CR', 'Right'];
  const values = zones.map((_, i) => {
    const offset = [0.15, 0.05, -0.08, 0, 0.12, -0.04, 0.18][i];
    return +(d.cdAvg + offset).toFixed(2);
  });

  const pad = { top: 16, right: 12, bottom: 28, left: 36 };
  const chartW = W - pad.left - pad.right;
  const chartH = H - pad.top - pad.bottom;
  const barW = chartW / zones.length;

  const minV = Math.min(...values) - 0.2;
  const maxV = Math.max(...values) + 0.2;
  const scaleY = v => pad.top + chartH - ((v - minV) / (maxV - minV)) * chartH;

  // Gridlines & Y axis labels
  ctx.strokeStyle = '#e5e7ef';
  ctx.lineWidth = 1;
  ctx.fillStyle = '#aaa';
  ctx.font = '9px Segoe UI';
  ctx.textAlign = 'right';
  for (let i = 0; i <= 4; i++) {
    const v = minV + (maxV - minV) * (i / 4);
    const y = scaleY(v);
    ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(W - pad.right, y); ctx.stroke();
    ctx.fillText(v.toFixed(1), pad.left - 4, y + 3);
  }

  // Bars
  values.forEach((v, i) => {
    const x = pad.left + i * barW + barW * 0.1;
    const bw = barW * 0.8;
    const y = scaleY(v);
    const bh = scaleY(minV) - y;

    ctx.fillStyle = v > d.cdAvg + 0.1 ? '#6c47ff' : v < d.cdAvg - 0.1 ? '#2da44e' : '#4b90ff';
    ctx.beginPath();
    ctx.roundRect(x, y, bw, bh, [3, 3, 0, 0]);
    ctx.fill();

    // Zone label
    ctx.fillStyle = '#888';
    ctx.textAlign = 'center';
    ctx.font = '8px Segoe UI';
    ctx.fillText(zones[i], x + bw / 2, H - pad.bottom + 10);

    // Value label
    ctx.fillStyle = '#555';
    ctx.font = 'bold 8px Segoe UI';
    ctx.fillText(v.toFixed(2), x + bw / 2, y - 3);
  });

  // Mean line
  const avgY = scaleY(d.cdAvg);
  ctx.strokeStyle = '#e6a700';
  ctx.lineWidth = 1.5;
  ctx.setLineDash([4, 3]);
  ctx.beginPath(); ctx.moveTo(pad.left, avgY); ctx.lineTo(W - pad.right, avgY); ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = '#e6a700';
  ctx.font = '9px Segoe UI';
  ctx.textAlign = 'left';
  ctx.fillText('Avg', W - pad.right + 2, avgY + 3);
}

// ── Date display ──────────────────────────────────────────────────────────
function updateDate() {
  const now = new Date();
  const fmt = `${now.getFullYear()}/${now.getMonth()+1}/${now.getDate()} ` +
    `${String(now.getHours()).padStart(2,'0')}:${String(now.getMinutes()).padStart(2,'0')}:${String(now.getSeconds()).padStart(2,'0')}`;
  document.getElementById('sidebar-date').textContent = fmt;
}

// ── Init ──────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  buildSigmaTable();
  buildDataTable();
  updateDate();
  setInterval(updateDate, 1000);

  document.getElementById('close-detail').addEventListener('click', closeDetail);
});
