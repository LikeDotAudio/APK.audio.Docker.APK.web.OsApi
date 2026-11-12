# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: the certificate, as a page (render_html)."""

import html
import json
import time

from .replies import advice
from .verdict import TONE, UNTESTED, score


def _edit_form(t, key, e):
    """The person's edits for one test: settings first, its values, its own min/max."""
    ed = t.get('edits') or {}
    kind = t.get('what') if t.get('verb') in ('set', 'rig') else ''
    rng = t.get('range') or [None, None]
    suggest = ''.join(
        f'<button type=button class=use data-line="{e(n["setting"])}">use {e(n["setting"])}</button>'
        for n in t.get('needs') or [])
    fields = (f'<label>Settings to make first <small>(one per line: HEADER VALUE — the GUI\'s own settings; '
              f'put back after)</small><textarea name=before rows=2 placeholder="FUNCtion SIN">'
              f'{e(chr(10).join(ed.get("before") or []))}</textarea></label>'
              f'<div class=adder><select name=head><option value="">add a setting…</option></select>'
              f'<select name=value></select><button type=button class=add>add</button>{suggest}</div>')
    if kind in ('numeric', 'integer'):
        fields += (f'<div class=row><label>min <input name=min inputmode=decimal value="{e(ed.get("min", ""))}" '
                   f'placeholder="{e(rng[0])}"></label><label>max <input name=max inputmode=decimal '
                   f'value="{e(ed.get("max", ""))}" placeholder="{e(rng[1])}"></label>'
                   f'<label>more values <input name=values value="{e(", ".join(ed.get("values") or []))}" '
                   f'placeholder="e.g. 0.5, 2"></label></div>'
                   f'<div class=note>Blank = the unit\'s own MIN/MAX. A value outside the unit\'s range is a '
                   f'refusal test: the unit must not take it.</div>')
    elif kind in ('enum', 'bool'):
        fields += (f'<label>values to try <input name=values value="{e(", ".join(ed.get("values") or []))}" '
                   f'placeholder="blank = every value the SDK names"></label>')
    elif t.get('verb') in ('get', 'nab') and '<' in str(t.get('scpi') or ''):
        fields += (f'<label>argument <input name=values value="{e(", ".join(ed.get("values") or []))}"></label>')
    return f'<details class=edit data-key="{e(key)}"><summary>Edit this test</summary>{fields}</details>'


def render_html(cert):
    e = lambda x: html.escape(str(x if x is not None else '—'))   # noqa: E731
    when = lambda ts: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts)) if ts else '—'  # noqa: E731
    live = set(cert.get('gui_commands') or [])
    untested = cert.get('verdict') == UNTESTED            # nothing to try again yet: only the whole GUI
    rows, helps = [], []
    for t in cert.get('tests') or []:
        key = f"{t.get('verb')}:{t.get('command')}"
        mine = key in live and t['name'] == t.get('command') and not untested
        steps = ''.join(
            f"<li><code>{e(s.get('send'))}</code> → {e(s.get('got', s.get('error')))}"
            f"<span class=ms>{e(s.get('ms'))} ms</span></li>" for s in t.get('steps') or [])
        extra = ''
        if t.get('range'):
            extra += f"<div class=note>range {e(t['range'][0])} … {e(t['range'][1])} (from the {e(t.get('range_from'))})</div>"
        if t.get('range_tried'):
            extra += f"<div class=note>tried {e(t['range_tried'][0])} … {e(t['range_tried'][1])} (edited)</div>"
        if t.get('edits', {}).get('before'):
            extra += f"<div class=note>made first: <code>{e('; '.join(t['edits']['before']))}</code> (edited)</div>"
        extra += ''.join(f'<div class=note>{e(n)}</div>' for n in t.get('notes') or [])
        if t.get('roles'):
            extra += ''.join(f'<div class=note><b>{e(k)}</b>: {e(v)}</div>' for k, v in t['roles'].items())
        # `or advice`: a certificate kept before help was written
        tips = [] if untested else (t.get('help') or advice(t, cert))
        help_ = ''.join(f'<div class=help>💡 {e(h)}</div>' for h in tips)
        if tips and t['verdict'] != 'pass':
            helps.append(f"<li><a href='#t{len(rows)}'>{e(t['name'])}</a> — {e(tips[0])}</li>")
        tags = (' <span class=tag>tried again</span>' if t.get('retried') else '') + \
               (' <span class=tag>edited</span>' if t.get('edits') else '')
        tick = (f"<label class=tick><input type=checkbox class=pick value='{e(key)}'"
                f"{' checked' if t['verdict'] in ('fail', 'timeout') else ''}> again</label>") if mine else ''
        rows.append(
            f"<tr id=t{len(rows)} class={TONE.get(t['verdict'], 'na')}><td><span class=pill>{e(t['verdict'])}</span>{tick}</td>"
            f"<td><b>{e(t['name'])}</b>{tags}<div class=sub>{e(t.get('verb'))} · <code>{e(t.get('scpi'))}</code></div>"
            f"<div class=sub>{e(t.get('what'))}</div>{extra}"
            f"{'<div class=why>' + e(t['why']) + '</div>' if t.get('why') else ''}{help_}"
            f"{_edit_form(t, key, e) if mine else ''}</td>"
            f"<td><ul>{steps}</ul></td></tr>")
    # What it never reached: a stopped run's remaining commands, ticked to finish them.
    points = score(cert)
    scpis = cert.get('scpi_of') or {}
    for key in points['pending']:
        verb, _, command = key.partition(':')
        rows.append(
            f"<tr id=t{len(rows)} class=warn><td><span class=pill>{e(UNTESTED)}</span><label class=tick>"
            f"<input type=checkbox class=pick value='{e(key)}' checked> run</label></td>"
            f"<td><b>{e(command)}</b><div class=sub>{e(verb)} · <code>{e(scpis.get(key))}</code></div>"
            f"<div class=sub>the run stopped before it got here</div></td><td></td></tr>")
    tally = dict(points['by'])
    if points['pending']:
        tally[UNTESTED] = len(points['pending'])
    counts = ' · '.join(f'{v} {k}' for k, v in sorted(tally.items()))
    percent = round(100 * points['passed'] / points['total']) if points['total'] else 0
    verdict = cert.get('verdict', '—')
    stopped = ''
    if cert.get('aborted'):
        hung = cert.get('hung') or {}
        where = (f"It stopped at <b>{e(hung.get('test'))}</b>: {e(hung.get('why'))}."
                 if hung else f"It stopped: {e(cert['aborted'])}.")
        left = (f"<b>{len(points['pending'])} command(s) were never tested.</b> They are listed at the end and "
                f"ticked; press <b>Finish the test</b> to run only those. " if points['pending'] else '')
        back = (f"<p><b>Its settings may not all be back as they were:</b> {e(cert['put_back'])}</p>"
                if cert.get('put_back') else '')
        stopped = (f"<section class=helpbox><h2>Why it stopped</h2><p>{where} A run stops at the first silence "
                   f"rather than keep asking a unit that may be hung, so this says nothing against the commands "
                   f"it never reached, and the answers before it stand.</p><p>{left}Silence is often a busy bench "
                   f"rather than a faulty unit: another run or panel on the same gateway, or the unit still "
                   f"working. Try it again before suspecting the unit.</p>{back}</section>")
    data = json.dumps({'slug': cert.get('slug'), 'setups': cert.get('setups') or {},
                       'again': 'Finish the test' if points['pending'] else 'Try again',
                       'allow_outputs': bool(cert.get('allow_outputs'))}).replace('</', '<\\/')
    retry = cert.get('retry')
    retried = (f"<dt>Tried again</dt><dd>{e(len(retry.get('tests') or []))} test(s) on {when(cert.get('finished'))}, "
               f"merged into the run of {when(retry.get('of'))}"
               f"{' — with your edits' if retry.get('edits') else ''}</dd>") if retry else ''
    helpbox = (f"<section class=helpbox><h2>Help</h2><ul>{''.join(helps)}</ul>"
               f"<p class=sub>Tick the tests to try again (the failed ones are ticked), edit any of them — a setting "
               f"to make first, the values it tries, your own min and max — and press <b>Try again</b>. Only the "
               f"ticked tests are run; the results replace theirs on this certificate. Every failure is also a "
               f"red-flag ticket.</p></section>") if helps else ''
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>GUI Certificate</title>
<style>
:root {{ --bg:#fbfaf7; --ink:#1d1d1b; --mute:#6b6b66; --line:#dedbd2; --ok:#1f7a3f; --bad:#b3261e; --warn:#9a6a00; --card:#fff; --tip:#eef4fb; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#141413; --ink:#ecebe6; --mute:#a3a29b; --line:#33332f; --ok:#5cc282; --bad:#f2867e; --warn:#e3b341; --card:#1d1d1b; --tip:#1d2733; }} }}
body {{ background:var(--bg); color:var(--ink); font:15px/1.45 system-ui, sans-serif; margin:0; padding:24px 16px; }}
main {{ max-width:1100px; margin:0 auto; }}
header, .helpbox {{ border:2px solid var(--line); border-radius:10px; padding:20px; background:var(--card); }}
.helpbox {{ margin-top:14px; background:var(--tip); }} .helpbox h2 {{ margin:0 0 6px; font-size:17px; }}
h1 {{ margin:0 0 4px; font-size:22px; }} .seal {{ float:right; font-size:20px; font-weight:700; padding:6px 14px; border-radius:8px; border:2px solid; }}
.score {{ float:right; clear:right; margin-top:8px; text-align:right; font-size:13px; color:var(--mute); }} .score b {{ display:block; font-size:24px; color:var(--ink); }}
.seal.ok {{ color:var(--ok); }} .seal.bad {{ color:var(--bad); }} .seal.warn {{ color:var(--warn); }}
dl {{ display:grid; grid-template-columns:max-content 1fr; gap:4px 16px; margin:14px 0 0; }} dt {{ color:var(--mute); }} dd {{ margin:0; overflow-wrap:anywhere; }}
.bar {{ position:sticky; top:0; z-index:2; display:flex; flex-wrap:wrap; gap:8px 14px; align-items:center; margin-top:14px; padding:10px 12px; background:var(--card); border:1px solid var(--line); border-radius:8px; }}
.bar .say {{ color:var(--mute); flex:1 1 220px; }}
button {{ font:inherit; padding:5px 12px; border-radius:6px; border:1px solid var(--line); background:var(--bg); color:var(--ink); cursor:pointer; }}
button.go {{ background:var(--ink); color:var(--bg); font-weight:600; }} button:disabled {{ opacity:.5; cursor:default; }}
table {{ width:100%; border-collapse:collapse; margin-top:14px; background:var(--card); table-layout:fixed; }}
/* Fixed columns: under auto layout the steps column (overflow-wrap:anywhere, so a min-content of one
   character) was squeezed to a letter per line by the long unbreakable SCPI in the command column. */
col.verdict {{ width:110px; }} col.cmd {{ width:38%; }} td {{ overflow-wrap:anywhere; }}
td {{ border-top:1px solid var(--line); padding:8px; vertical-align:top; }}
ul {{ margin:0; padding-left:16px; }} li {{ overflow-wrap:anywhere; }} code {{ font-size:13px; }}
.ms {{ color:var(--mute); margin-left:8px; font-size:12px; }} .sub, .note {{ color:var(--mute); font-size:13px; }}
.why {{ margin-top:4px; font-weight:600; }} .pill {{ font-weight:700; font-size:12px; text-transform:uppercase; display:block; }}
.help {{ margin-top:6px; padding:6px 8px; border-radius:6px; background:var(--tip); font-size:14px; }}
.tag {{ font-size:11px; border:1px solid var(--line); border-radius:4px; padding:0 5px; color:var(--mute); }}
.tick {{ display:block; margin-top:6px; font-size:13px; color:var(--mute); }}
details.edit {{ margin-top:6px; font-size:14px; }} details.edit summary {{ cursor:pointer; color:var(--mute); }}
details.edit label {{ display:block; margin-top:6px; }} details.edit .row {{ display:flex; flex-wrap:wrap; gap:8px; }}
details.edit .row label {{ flex:1 1 120px; }} textarea, input:not([type=checkbox]), select {{ font:13px ui-monospace, monospace; width:100%; box-sizing:border-box; padding:4px; border:1px solid var(--line); border-radius:4px; background:var(--bg); color:var(--ink); }}
.adder {{ display:flex; flex-wrap:wrap; gap:6px; margin-top:4px; }} .adder select {{ width:auto; flex:1 1 140px; }}
tr.ok .pill {{ color:var(--ok); }} tr.bad .pill, tr.bad .why {{ color:var(--bad); }} tr.warn .pill, tr.warn .why {{ color:var(--warn); }}
@media (max-width:700px) {{ table {{ table-layout:auto; }} td {{ display:block; width:auto !important; }} }}
@media print {{ body {{ background:#fff; color:#000; }} .bar, .tick, details.edit, .helpbox p {{ display:none; }} }}
</style></head><body><main>
<header><span class="seal {TONE.get(verdict, 'na')}">{e(verdict).upper()}</span>
<div class=score><b>{points['passed']} / {points['total']}</b>{percent}% of the commands it tested pass{f"<br>{points['settled']} never sent" if points.get('settled') else ''}</div>
<h1>GUI Certificate — {e(cert.get('model'))} <small>{e(cert.get('family'))}</small></h1>
<div class=sub>Every command this unit's GUI drives, tested on this unit.</div>
<dl>
<dt>Unit</dt><dd>{e(cert.get('idn'))}</dd>
<dt>Serial</dt><dd>{e(cert.get('serial'))}</dd><dt>Firmware</dt><dd>{e(cert.get('firmware'))}</dd>
<dt>Resource</dt><dd>{e(cert.get('resource'))}</dd><dt>Panel</dt><dd>{e(cert.get('slug'))}</dd>
<dt>Tested</dt><dd>{when(cert.get('started'))} → {when(cert.get('finished'))}</dd>
{retried}
<dt>Result</dt><dd>{e(counts)}</dd>
<dt>GUI commands</dt><dd>{e(len(cert.get('gui_commands') or []))} (gui {e(cert.get('gui_hash'))}, sdk {e(cert.get('sdk_hash'))})</dd>
<dt>Outputs</dt><dd>{'allowed to switch on' if cert.get('allow_outputs') else 'kept off; switching on withheld'}</dd>
{'<dt>Aborted</dt><dd>' + e(cert['aborted']) + '</dd>' if cert.get('aborted') else ''}
</dl></header>
{stopped}
{helpbox}
<div class=bar>
<button type=button class=go id=again{' hidden' if untested else ''}>Try again</button>
<button type=button id=failed{' hidden' if untested else ''}>Tick the failed</button>
<button type=button id=none{' hidden' if untested else ''}>Untick all</button>
<button type=button{' class=go' if untested else ''} id=whole>{'Test this GUI' if untested else 'Test the whole GUI again'}</button>
<label><input type=checkbox id=outputs{' checked' if cert.get('allow_outputs') else ''}> outputs may be switched on — nothing is connected</label>
<span class=say id=say></span>
</div>
<table><colgroup><col class=verdict><col class=cmd><col class=steps></colgroup>{''.join(rows)}</table>
</main>
<script type=application/json id=cert-data>{data}</script>
<script>{_PAGE_JS}</script>
</body></html>"""


_PAGE_JS = r"""
(() => {
  const D = JSON.parse(document.getElementById('cert-data').textContent);
  const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const say = (t) => { $('#say').textContent = t; };
  const picks = () => $$('.pick');
  const count = () => { const n = picks().filter(p => p.checked).length; $('#again').textContent = n ? `${D.again} (${n})` : D.again; $('#again').disabled = !n; };
  // the setting adder: the GUI's own enum settings, and their values
  for (const d of $$('details.edit')) {
    const head = $('select[name=head]', d), value = $('select[name=value]', d), box = $('textarea[name=before]', d);
    for (const h of Object.keys(D.setups).sort()) head.add(new Option(h, h));
    head.onchange = () => { value.innerHTML = ''; for (const v of D.setups[head.value] || []) value.add(new Option(v, v)); };
    const add = (line) => { box.value = (box.value.trim() ? box.value.trim() + '\n' : '') + line; mark(d); };
    $('button.add', d).onclick = () => { if (head.value && value.value) add(`${head.value} ${value.value}`); };
    for (const b of $$('button.use', d)) b.onclick = () => add(b.dataset.line);
    d.addEventListener('input', () => mark(d));
  }
  function mark(d) { const p = $(`.pick[value="${CSS.escape(d.dataset.key)}"]`); if (p) { p.checked = true; count(); } }
  function edits(keys) {
    const out = {};
    for (const d of $$('details.edit')) {
      if (!keys.includes(d.dataset.key)) continue;
      const ed = {}, f = (n) => { const el = $(`[name=${n}]`, d); return el ? el.value.trim() : ''; };
      if (f('before')) ed.before = f('before').split('\n').map(s => s.trim()).filter(Boolean);
      if (f('values')) ed.values = f('values').split(/[,\n]/).map(s => s.trim()).filter(Boolean);
      if (f('min') !== '') ed.min = f('min');
      if (f('max') !== '') ed.max = f('max');
      if (Object.keys(ed).length) out[d.dataset.key] = ed;
    }
    return out;
  }
  const buttons = () => $$('.bar button');
  async function go(body) {
    buttons().forEach(b => b.disabled = true);
    say('starting…');
    try {
      const res = await fetch('/api/os/certify', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug: D.slug, allow_outputs: $('#outputs').checked, ...body }) });
      const st = await res.json();
      if (!res.ok) { say(st.error || `HTTP ${res.status}`); buttons().forEach(b => b.disabled = false); count(); return; }
    } catch (err) { say(`the OS API did not answer: ${err.message}`); buttons().forEach(b => b.disabled = false); count(); return; }
    poll();
  }
  async function poll() {
    let st = {};
    try { st = await (await fetch(`/api/os/certify?slug=${encodeURIComponent(D.slug)}`, { cache: 'no-store' })).json(); } catch (err) { /* keep polling */ }
    if (st.running) {
      const p = st.progress || {};
      say(`${p.done || 0} / ${p.total || '?'} — ${p.now || ''}${p.held ? ' (waiting: ' + p.held + ')' : ''}`);
      return setTimeout(poll, 1000);
    }
    say(`done — ${st.verdict || 'no certificate'}${st.why ? ': ' + st.why : ''}. Loading the new certificate…`);
    setTimeout(() => location.reload(), 600);
  }
  $('#again').onclick = () => { const keys = picks().filter(p => p.checked).map(p => p.value); go({ retry: keys, edits: edits(keys) }); };
  $('#failed').onclick = () => { picks().forEach(p => p.checked = !!p.closest('tr.bad')); count(); };
  $('#none').onclick = () => { picks().forEach(p => p.checked = false); count(); };
  $('#whole').onclick = () => go({});
  picks().forEach(p => p.onchange = count);
  count();
  // Opened while this unit is already being tested: follow that run, and reload when it ends.
  fetch(`/api/os/certify?slug=${encodeURIComponent(D.slug)}`, { cache: 'no-store' }).then(r => r.json())
    .then(st => { if (st.running) { buttons().forEach(b => b.disabled = true); poll(); } }).catch(() => {});
})();
"""
