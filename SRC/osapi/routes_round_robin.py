# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/captures/graphs — a meter over time: one graph per function the round robin reads.

    GET /api/os/captures/round-robin                 the round robin's state: units, their cycle, last values
    GET /api/os/captures/graphs?device=&since=-3600  the page: one live graph per Reading/RoundRobin/<function>
                                                     (and per READ ALWAYS reading), refreshed every few seconds

The data is /api/os/captures/reads (the CAPTURE.Recorder agent's file); this only draws it.
"""


from osapi.routing import GET
from osapi.routes_captures import _arg, _recorder


@GET.route('/api/os/captures/round-robin', '/api/captures/round-robin')
def get_round_robin(self, path, qs):
    rec = _recorder(self)
    if rec is None:
        return None
    rounder = rec.status().get('round_robin')
    return self.send_json(rounder if rounder is not None else {'error': 'the round robin is off'})


PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>Meter Over Time</title>
<style>
:root { --bg:#fbfaf7; --card:#fff; --ink:#1d1d1b; --mute:#6b6b66; --line:#e4e1d8; --grid:#eeece6; --series:#2f6fb3; }
@media (prefers-color-scheme: dark) { :root { --bg:#141413; --card:#1d1d1b; --ink:#ecebe6; --mute:#a3a29b; --line:#33332f; --grid:#2a2a27; --series:#6aa7ea; } }
body { margin:0; padding:20px 16px; background:var(--bg); color:var(--ink); font:14px/1.4 system-ui, sans-serif; }
h1 { font-size:18px; margin:0 0 2px; } .sub { color:var(--mute); margin-bottom:14px; overflow-wrap:anywhere; }
.grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(min(100%, 420px), 1fr)); gap:14px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px 14px; }
.head { display:flex; justify-content:space-between; align-items:baseline; gap:8px; }
.name { font-weight:600; } .now { font-variant-numeric:tabular-nums; font-size:20px; font-weight:600; }
.meta { color:var(--mute); font-size:12px; } svg { width:100%; height:160px; display:block; margin-top:6px; }
.axis { fill:var(--mute); font-size:10px; } .gl { stroke:var(--grid); } .ln { fill:none; stroke:var(--series); stroke-width:2; }
.dot { fill:var(--series); } .empty { color:var(--mute); padding:40px 0; text-align:center; }
select { font:inherit; background:var(--card); color:var(--ink); border:1px solid var(--line); border-radius:6px; padding:2px 6px; }
</style></head><body>
<h1>Meter over time</h1>
<div class=sub id=sub></div>
<div class=sub>Window <select id=win><option value=600>10 min</option><option value=3600 selected>1 hour</option>
<option value=21600>6 hours</option><option value=86400>24 hours</option></select></div>
<div class=grid id=grid></div>
<script>
const DEVICE = __DEVICE__;
const NS = 'http://www.w3.org/2000/svg';
const OVER = 9.0e37;                       // SCPI overload (+9.9E+37): drawn as a gap, said as OVERLOAD
const fmt = v => Math.abs(v) >= 1e4 || (Math.abs(v) < 1e-3 && v !== 0) ? v.toExponential(4) : (+v.toPrecision(6)).toString();
const el = (n, a) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); return e; };
function draw(card, pts, unit) {
  const svg = card.querySelector('svg'); svg.replaceChildren();
  const W = svg.clientWidth || 400, H = 160, L = 56, R = 8, T = 8, B = 20;
  const good = pts.filter(p => Math.abs(p.v) < OVER);
  if (!good.length) { svg.append(el('text', { x: W / 2, y: H / 2, 'text-anchor': 'middle', class: 'axis' })); svg.lastChild.textContent = 'no reading yet'; return; }
  let lo = Math.min(...good.map(p => p.v)), hi = Math.max(...good.map(p => p.v));
  if (lo === hi) { lo -= Math.abs(lo) * 0.01 || 1; hi += Math.abs(hi) * 0.01 || 1; }
  const t0 = pts[0].t, t1 = Math.max(pts[pts.length - 1].t, t0 + 1);
  const x = t => L + (t - t0) / (t1 - t0) * (W - L - R), y = v => T + (hi - v) / (hi - lo) * (H - T - B);
  for (let i = 0; i <= 3; i++) {
    const v = lo + (hi - lo) * i / 3, yy = y(v);
    svg.append(el('line', { x1: L, x2: W - R, y1: yy, y2: yy, class: 'gl' }));
    const lab = el('text', { x: L - 4, y: yy + 3, 'text-anchor': 'end', class: 'axis' }); lab.textContent = fmt(v); svg.append(lab);
  }
  for (const [t, a] of [[t0, 'start'], [t1, 'end']]) {
    const lab = el('text', { x: x(t), y: H - 4, 'text-anchor': a, class: 'axis' });
    lab.textContent = new Date(t * 1000).toLocaleTimeString(); svg.append(lab);
  }
  let d = '', pen = false;
  for (const p of pts) {
    if (Math.abs(p.v) >= OVER) { pen = false; continue; }
    d += (pen ? 'L' : 'M') + x(p.t).toFixed(1) + ' ' + y(p.v).toFixed(1); pen = true;
  }
  svg.append(el('path', { d, class: 'ln' }));
  const last = good[good.length - 1]; svg.append(el('circle', { cx: x(last.t), cy: y(last.v), r: 3, class: 'dot' }));
}
async function refresh() {
  const win = +document.getElementById('win').value;
  const res = await fetch(`/api/os/captures/reads?device=${encodeURIComponent(DEVICE)}&since=-${win}&limit=20000`, { cache: 'no-store' });
  const reads = (await res.json()).reads || [];
  const series = new Map();
  for (const r of reads) {
    if (!r.leaf.startsWith('Reading/')) continue;
    let body; try { body = JSON.parse(r.value); } catch (e) { body = { value: r.value }; }
    const v = typeof body.value === 'number' ? body.value : parseFloat(body.value);
    if (!isFinite(v)) continue;
    if (!series.has(r.leaf)) series.set(r.leaf, { unit: body.unit || '', pts: [] });
    series.get(r.leaf).pts.push({ t: r.ts, v });
  }
  document.getElementById('sub').textContent = `${DEVICE} — ${series.size} measurements, ${reads.length} reads in the window`;
  const grid = document.getElementById('grid');
  if (!series.size) { grid.innerHTML = '<div class="card empty">Nothing read in this window yet.</div>'; return; }
  const keys = [...series.keys()].sort((a, b) => (b.includes('RoundRobin') - a.includes('RoundRobin')) || a.localeCompare(b));
  for (const leaf of keys) {
    const s = series.get(leaf), id = 'c_' + leaf.replace(/[^A-Za-z0-9]/g, '_');
    let card = document.getElementById(id);
    if (!card) {
      card = document.createElement('div'); card.className = 'card'; card.id = id;
      card.innerHTML = '<div class=head><span class=name></span><span class=now></span></div><div class=meta></div><svg></svg>';
      card.querySelector('.name').textContent = leaf.replace(/^Reading\\/(RoundRobin\\/)?/, '').replace(/_/g, ' ');
      grid.append(card);
    }
    const last = s.pts[s.pts.length - 1];
    card.querySelector('.now').textContent = Math.abs(last.v) >= OVER ? 'OVERLOAD' : `${fmt(last.v)} ${s.unit}`;
    card.querySelector('.meta').textContent = `${s.pts.length} points · last ${new Date(last.t * 1000).toLocaleTimeString()}`;
    draw(card, s.pts, s.unit);
  }
}
document.getElementById('win').onchange = refresh;
refresh(); setInterval(refresh, 3000);
</script></body></html>"""


@GET.route('/api/os/captures/graphs', '/api/captures/graphs')
def get_capture_graphs(self, path, qs):
    import json
    device = _arg(qs, 'device')
    body = PAGE.replace('__DEVICE__', json.dumps(device).replace('<', '\\u003c')).encode('utf-8')
    self.send_response(200)
    self.send_header('Content-Type', 'text/html; charset=utf-8')
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    self.wfile.write(body)
    return None
