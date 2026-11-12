# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The instrument page's script, part two: the panel's approval, the rows, CERTIFY ALL, recover and the logs."""


SCRIPT_CERTIFY = """\
/* WHICH RULE UNLOCKED THE PANEL (ROAD-3608): the whole-GUI certificate, or every command
   the panel drives passing its own Certify try here (same SDK, under valid_days) — or why
   neither does yet. Read from the book again a moment after each try. */
let PANEL = null, panelTimer = null;
/* Light green while approved; anything else (not unlocked, being certified, no panel) is the plain page. */
function paintApproved() {
  const on = !!(PANEL && PANEL.valid && !PANEL.error);
  document.body.classList.toggle('approved', on);
  document.body.title = on ? 'Approved — ' + panelLine() : '';
}
function panelLine() {
  if (!PANEL) return 'Panel: no live panel for this unit';
  if (PANEL.error) return 'Panel: ' + PANEL.error;
  if (PANEL.running) return 'Panel: being certified now';
  if (PANEL.valid) return 'Panel: unlocked by ' + (PANEL.unlocked_by === 'command tries' ? 'the command tries'
    : PANEL.unlocked_by === 'declared' ? 'its declaration' : 'the whole-GUI certificate') + ' — ' + (PANEL.rule || '');
  return 'Panel: not unlocked — certificate: ' + (PANEL.why || '?') + (PANEL.tries_why ? ' · tries: ' + PANEL.tries_why : '');
}
function rereadPanel() {
  clearTimeout(panelTimer);
  panelTimer = setTimeout(async () => {
    try { PANEL = (await (await fetch('/api/instrument/certify?' + qs)).json()).panel || null; } catch (_) { return; }
    refreshSummary();
  }, 1500);
}
const ROWS = [];
const MARK = {pass: '✓ certified', fail: '✗ failed', timeout: '⏱ timed out', withheld: '— withheld',
              'not exercised': '— not exercised', expected: '◌ fails, as declared', desync: '⇄ out of step',
              absent: '⊘ not fitted'};
function paint(tr) {
  const rec = CERT[tr.certName];
  const el = tr.certState;
  /* NEVER CERTIFIED IS A BUTTON (owner, 2026-11-11): one Certify try of this command. */
  if (!rec) {
    el.className = 'cert never'; el.textContent = ''; el.title = '';
    const b = document.createElement('button'); b.type = 'button'; b.textContent = 'never certified';
    b.title = 'certify ' + tr.certName + ' on this unit — one try';
    b.onclick = async () => { b.disabled = true; b.textContent = 'certifying…';
      try { await tr.certifyTry(); } finally { if (b.isConnected) { b.disabled = false; b.textContent = 'never certified'; } } };
    el.append(b);
    return;
  }
  el.className = 'cert ' + rec.last.replace(/ /g, '-');
  const n = Object.values(rec.counts || {}).reduce((a, b) => a + b, 0);
  el.textContent = (MARK[rec.last] || rec.last) + ' · ' + (rec.counts.pass || 0) + '/' + n
    + (rec.min != null || rec.max != null
       ? ' · ' + (rec.min ?? '?') + ' … ' + (rec.max ?? '?') + (rec.range_from && rec.range_from !== 'unit' ? ' (' + rec.range_from + ')' : '')
       : '')
    + FROM(rec);
  if (rec.inherited) el.classList.add('inherited');
  el.title = (rec.inherited ? 'not tried on this unit — the result of the same model '
              + (rec.inherited.resource || '') + (rec.inherited.serial && rec.inherited.serial !== '0' ? ' serial ' + rec.inherited.serial : '')
              + '\\n' : '')
    + (rec.answer != null ? 'answered ' + rec.answer + '\\n' : '')
    + (rec.tried ? 'sent ' + rec.tried.map(x => x.sent + ' → ' + x.read + (x.agreed ? '' : ' ✗')).join(', ') + '\\n' : '')
    + (rec.why ? rec.why + '\\n' : '') + 'last tried ' + new Date(rec.ts * 1000).toLocaleString()
    + '\\n' + Object.entries(rec.counts).map(([k, v]) => v + ' ' + k).join(', ')
    + (rec.allow_outputs != null ? '\\nlast try ' + OUTPUTS_SAID(rec.allow_outputs) : '');
}
function summarise() {
  const box = document.getElementById('cert-summary');
  box.textContent = '';
  const outputs = document.createElement('label'); outputs.className = 'outputs';
  outputs.title = 'ticked: every Certify try may switch an output/input state ON (OUTPut ON) — only with nothing'
    + ' connected to this unit · unticked: ON is withheld · never remembered: unticked on every page load'
    + ' · ticked, CERTIFY ALL LEFT also takes the commands last withheld';
  outputs.append(OUTPUTS, ' nothing is connected — outputs may switch on');
  box.append(document.createElement('span'),
             certifyAll(ROWS, 'CERTIFY ALL LEFT', 'every command on the page never tried', 'left'), outputs, ' ',
             certifyAll(ROWS, 'RETRY FAILED', 'every command on the page whose last try failed', 'failed'),
             ' ', clearFailures());
  const rule = document.createElement('div'); rule.className = 'panel-rule';
  box.append(rule);
  refreshSummary();
}
/* CLEAR FAILURES (owner, 2026-11-11): this unit's failed tries so far are set aside on the
   server — kept in the book, gone from the record — and the page reads the record again:
   a command that only ever failed reads "never certified", one that passed before reads its pass. */
function clearFailures() {
  const wrap = document.createElement('span');
  const button = document.createElement('button'); button.type = 'button'; button.textContent = 'CLEAR FAILURES';
  button.title = 'set aside every failed try on this unit (kept in the book, no longer shown or counted)';
  const note = document.createElement('output');
  wrap.append(button, ' ', note);
  button.onclick = async () => {
    button.disabled = true; note.textContent = 'clearing…';
    try {
      const r = await fetch('/api/instrument/certify/clear', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model, family: Q.family})});
      const body = await r.json();
      if (!r.ok) throw new Error(body.error || ('HTTP ' + r.status));
      const c = await (await fetch('/api/instrument/certify?' + qs)).json();
      CERT = c.commands || {};
      PANEL = c.panel || PANEL;
      for (const tr of ROWS) paint(tr);
      refreshSummary();
      note.textContent = body.cleared + ' failed tr' + (body.cleared === 1 ? 'y' : 'ies') + ' cleared';
    } catch (e) { note.textContent = 'not cleared — ' + e.message; }
    button.disabled = false;
  };
  return wrap;
}
function learn(name, body) {
  if (!body.verdict || body.verdict === 'aborted') return;
  const was = (CERT[name] && !CERT[name].inherited) ? CERT[name] : {};
  const rng = body.range && body.range.some(x => x != null) ? body.range : null;
  CERT[name] = {last: body.verdict, why: body.why, ts: body.finished || Date.now() / 1000,
                min: rng ? rng[0] : was.min, max: rng ? rng[1] : was.max,
                range_from: rng ? body.range_from : was.range_from,
                answer: body.answer ?? was.answer, tried: body.tried || was.tried,
                allow_outputs: body.allow_outputs,
                counts: body.tries || Object.assign({}, was.counts, {[body.verdict]: (was.counts || {})[body.verdict] + 1 || 1})};
  for (const tr of ROWS) if (tr.certName === name) paint(tr);
  refreshSummary();
  rereadPanel();
}
function refreshSummary() {
  const line = document.getElementById('cert-summary').firstChild;
  if (!line) return;
  const tally = {};
  for (const tr of ROWS) { const k = (CERT[tr.certName] || {}).last || 'never'; tally[k] = (tally[k] || 0) + 1; }
  const order = ['pass', 'fail', 'timeout', 'desync', 'expected', 'absent', 'withheld', 'not exercised', 'never'];
  const text = 'Certificate on this unit: ' + order.filter(k => tally[k])
    .map(k => tally[k] + ' ' + (k === 'pass' ? 'certified' : k === 'never' ? 'never tried'
        : k === 'expected' ? 'failing as declared' : k === 'absent' ? 'not fitted' : k)).join(' · ')
    + ' — of ' + ROWS.length + ' commands ';
  line.textContent = text;
  const rule = document.querySelector('#cert-summary .panel-rule');
  if (rule) { rule.textContent = panelLine(); rule.classList.toggle('unlocked', !!(PANEL && PANEL.valid)); }
  paintApproved();
}
/* CERTIFY ALL — TIRELESS. Pass after pass, ONE COMMAND AT A TIME, over every
   command whose latest try did not pass (Shift-click: the certified ones too, on
   the first pass). A try that fails, times out, comes back out of step or hangs
   the unit is followed by RESET AS NEEDED — /api/instrument/recover: *CLS, *RST,
   *OPC?, *CLS and an *IDN? that answers as this unit — asked again, each wait
   longer (RECOVER_WAITS_S, then the last one for ever), until the unit is back;
   then the command is tried again, up to RETRIES times a pass. A verdict no
   retry can change (withheld, failing as declared, not exercised, not fitted) is settled.
   The run ends when everything is settled or certified, or after IDLE_PASSES
   passes in a row that won nothing; pressing it again stops after the try in
   flight, or cuts a wait short. */
const SETTLED = new Set(['pass', 'withheld', 'expected', 'not exercised', 'absent']);
const RETRIES = 3;
const IDLE_PASSES = 2;
const RECOVER_WAITS_S = [0, 5, 15, 30, 60, 120];
async function recoverUnit(me, say) {
  for (let round = 0; !me.stop; round++) {
    const wait = RECOVER_WAITS_S[Math.min(round, RECOVER_WAITS_S.length - 1)];
    for (let s = wait; s > 0 && !me.stop; s--) {
      say('resetting the unit — round ' + (round + 1) + ' in ' + s + ' s…');
      await new Promise(r => { me.wake = r; setTimeout(r, 1000); });
    }
    if (me.stop) return false;
    // Gentle first (*CLS, *IDN?): a unit that only waited behind other askers keeps its setup.
    const gentle = round < 2;
    say((gentle ? 'clearing the unit' : 'resetting the unit') + ' — round ' + (round + 1)
        + (gentle ? ' (*CLS, *IDN?)…' : ' (*CLS, *RST, *OPC?, *CLS, *IDN?)…'));
    let body;
    try {
      const r = await fetch('/api/instrument/recover', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model, family: Q.family, gentle})});
      /* An OS API that is restarting answers with the gateway's HTML error page, not
         JSON: say that, rather than a SyntaxError about '<' (owner's 33220A run, 2026-11-11). */
      const text = await r.text();
      try { body = JSON.parse(text); }
      catch (_) { body = {ok: false, why: 'the OS API did not answer (HTTP ' + r.status + ', restarting?)'}; }
    } catch (e) { body = {ok: false, why: 'the OS API did not answer (restarting?)'}; }
    me.resets++;
    me.log.push({at: Date.now() / 1000, pass: me.pass, reset: round + 1, gentle, ok: !!body.ok,
                 why: body.why || body.error || '', steps: body.steps || [], flushed: body.flushed || []});
    /* A clear that worked settles the note: "last reset" is only a reset that never came back. */
    if (body.ok) { me.lastReset = ''; return true; }
    me.lastReset = body.why || body.error || 'no answer';
  }
  return false;
}
/* TWO RUNS, NOT ONE (owner, 2026-11-07). CERTIFY ALL (LEFT) takes only what was NEVER
   TRIED — a failed command is skipped, not ground through again on every press; RETRY
   FAILED takes only what last failed (fail, timeout, desync, error, aborted), tirelessly,
   with the resets. Shift-click either: every command, certified ones too, on its first pass. */
/* WITHHELD IS LEFT ONLY WITH THE BOX TICKED: a command withheld for want of "outputs may
   switch on" is still left to win once it is ticked; unticked it stays settled, never retried. */
const UNTRIED = tr => { const v = (CERT[tr.certName] || {}).last; return !v || (v === 'withheld' && outputsAllowed()); };
const FAILED = tr => { const v = (CERT[tr.certName] || {}).last; return !!v && !SETTLED.has(v); };
function certifyAll(rows, label, what, mode) {
  const wanted = mode === 'failed' ? FAILED : UNTRIED;
  const wrap = document.createElement('span'); wrap.className = 'certify-all';
  const button = document.createElement('button'); button.textContent = label;
  button.title = 'certify ' + what + ' tirelessly — retried, the unit reset as needed, pass after pass'
    + ' until nothing is left to win · Shift-click to try the certified ones again too';
  const progress = document.createElement('output');
  wrap.append(button, ' ', progress);
  let run = null;
  button.onclick = async e => {
    if (run) { run.stop = true; if (run.wake) run.wake(); return; }
    const me = run = {stop: false, resets: 0, log: [], pass: 0, started: Date.now() / 1000, label};
    logBox.textContent = '';
    button.textContent = 'Stop'; button.classList.add('stop');
    const t0 = performance.now();
    const secs = () => ((performance.now() - t0) / 1000).toFixed(0) + ' s';
    let tried = 0, passed = 0, pass = 0, idle = 0, everyone = e.shiftKey;
    // A never-tried command that fails in this run is FAILED now: it drops out of a
    // CERTIFY ALL on the next pass, and waits for RETRY FAILED.
    // A command that came back withheld in THIS run is done for the run, ticked or not
    // (a do off the allowlist is withheld too): one try a press, not one a pass.
    const done = new Set();
    const open = () => rows.filter(tr => !done.has(tr) && (everyone || wanted(tr)));
    while (!me.stop) {
      const todo = open();
      everyone = false;
      if (!todo.length) break;
      pass++; me.pass = pass;
      let won = 0, n = 0;
      for (const tr of todo) {
        if (me.stop) break;
        n++;
        for (let k = 1; k <= RETRIES && !me.stop; k++) {
          const say = msg => progress.textContent = 'pass ' + pass + ' · ' + n + ' of ' + todo.length
            + ' — ' + tr.certName + (k > 1 ? ' (try ' + k + ')' : '') + ' · ' + msg;
          say('certifying…');
          tr.scrollIntoView({block: 'nearest'});
          const body = await tr.certifyTry();
          tried++;
          me.log.push({at: Date.now() / 1000, pass, n, of: todo.length, command: tr.certName, try: k,
                       verdict: body.verdict || 'error', why: body.why || (body.verdict ? '' : body.error || ''),
                       answer: body.answer, tried: body.tried, range: body.range, range_from: body.range_from,
                       needs: body.needs, ms: body.ms, steps: body.steps});
          if (me.log.length %% 10 === 0) saveLog(me);
          if (body.verdict === 'pass') { passed++; won++; break; }
          if (body.verdict === 'withheld') done.add(tr);
          if (SETTLED.has(body.verdict)) break;
          // Anything else — fail, timeout, desync, hung, aborted, no answer: reset, try again.
          if (!await recoverUnit(me, say)) break;
        }
      }
      idle = won ? 0 : idle + 1;
      if (idle >= IDLE_PASSES) break;
    }
    const left = open();
    progress.textContent = (me.stop ? 'stopped' : left.length ? 'nothing more to win' : 'all settled')
      + ' after ' + pass + ' pass' + (pass === 1 ? '' : 'es') + ' · ' + tried + ' tries · ' + passed
      + ' certified · ' + me.resets + ' reset' + (me.resets === 1 ? '' : 's') + ' · ' + secs()
      + (left.length ? ' · ' + left.length + ' left: ' + left.slice(0, 8).map(tr => tr.certName).join(', ')
         + (left.length > 8 ? '…' : '') : '')
      + (me.lastReset ? ' · last reset: ' + me.lastReset : '');
    me.finished = Date.now() / 1000;
    me.summary = progress.textContent;
    await saveLog(me);
    showLog(logBox, me);
    button.textContent = label; button.classList.remove('stop');
    run = null;
  };
  const logBox = document.createElement('div');
  wrap.append(logBox);
  return wrap;
}
/* THE SHMOO LOG. Every try of a CERTIFY ALL — which pass, which command, which try,
   the verdict, what the unit answered, every value sent and what came back, the
   MIN … MAX, the mode it needed — and every reset, in order. Saved in the
   certificate book as the run goes (every 10 entries, and at the end), shown under
   the button when it ends, and downloadable as text; earlier runs are listed by
   the summary at the top (GET /api/instrument/certify/log). */
async function saveLog(me) {
  try {
    const r = await fetch('/api/instrument/certify/log', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model, id: me.id,
                            label: me.label, summary: me.summary || '', started: me.started,
                            finished: me.finished || null, entries: me.log})});
    const b = await r.json();
    if (b.id) me.id = b.id;
  } catch (_) { /* the run goes on; the next save carries everything */ }
}
const clock = t => new Date(t * 1000).toLocaleTimeString();
/* A FAILED ENTRY: a try whose verdict is not a pass and not a deliberate hold, or a
   reset that did not come back (owner, 2026-11-11: "focus more on failures"). */
const NOT_FAILED = new Set(['pass', 'certified', 'qualified', 'withheld', 'not exercised', 'expected', 'absent']);
const isFailure = e => e.reset ? !e.ok : !NOT_FAILED.has(e.verdict);
function logText(run, onlyFailures) {
  const all = run.entries || run.log || [];
  const shown = onlyFailures ? all.filter(isFailure) : all;
  const L = [(onlyFailures ? 'FAILURES · ' : '') + (run.label || 'CERTIFY ALL') + ' · ' + Q.model + ' · ' + Q.resource,
             'started ' + new Date(run.started * 1000).toLocaleString()
             + (run.finished ? ' · finished ' + new Date(run.finished * 1000).toLocaleString() : ' · (still running or cut short)'),
             run.summary || '', onlyFailures ? shown.length + ' failed entr' + (shown.length === 1 ? 'y' : 'ies') + ' of ' + all.length : '', ''];
  for (const e of shown) {
    if (e.reset) {
      L.push(clock(e.at) + '  pass ' + e.pass + '  ⟲ ' + (e.gentle ? 'CLEAR' : 'RESET') + ' round ' + e.reset + ' — ' + (e.ok ? 'back in step' : 'not back: ' + e.why)
             + (e.steps.length ? '  [' + e.steps.join(' · ') + ']' : '')
             + (e.flushed && e.flushed.length ? '  flushed ' + e.flushed.join(', ') : ''));
      continue;
    }
    const bits = [MARK[e.verdict] || e.verdict];
    if (e.answer != null) bits.push('answered ' + e.answer);
    if (e.range && e.range.some(x => x != null)) bits.push('range ' + (e.range[0] ?? '?') + ' … ' + (e.range[1] ?? '?') + ' (' + e.range_from + ')');
    if (e.tried) bits.push('sent ' + e.tried.map(x => x.sent + ' → ' + x.read + (x.agreed ? '' : ' ✗')).join(', '));
    if (e.needs) bits.push('needs ' + e.needs.map(x => x.value + ' under ' + x.setting).join(', '));
    if (e.why) bits.push(e.why);
    if (e.ms != null) bits.push((e.ms / 1000).toFixed(1) + ' s');
    L.push(clock(e.at) + '  pass ' + e.pass + '  ' + e.n + '/' + e.of + '  ' + e.command
           + (e.try > 1 ? ' (try ' + e.try + ')' : '') + '  ' + bits.join(' · '));
  }
  return L.join('\\n');
}
function showLog(box, run) {
  box.textContent = '';
  const d = document.createElement('details'); d.open = true;
  const sum = document.createElement('summary');
  const n = (run.entries || run.log || []).length;
  sum.textContent = 'log of this run — ' + n + ' entr' + (n === 1 ? 'y' : 'ies') + (run.id ? ' · saved as #' + run.id : '') + ' ';
  const text = logText(run);
  const dl = document.createElement('a'); dl.textContent = 'download .txt';
  dl.href = URL.createObjectURL(new Blob([text], {type: 'text/plain'}));
  dl.download = 'certify-' + Q.model + '-' + (run.id || 'run') + '.txt';
  const bad = (run.entries || run.log || []).filter(isFailure).length;
  const fdl = document.createElement('a'); fdl.textContent = 'download failures (' + bad + ')';
  fdl.href = URL.createObjectURL(new Blob([logText(run, true)], {type: 'text/plain'}));
  fdl.download = 'certify-' + Q.model + '-' + (run.id || 'run') + '-failures.txt';
  fdl.style.marginLeft = '1em'; if (bad) fdl.style.color = '#c33';
  sum.append(dl, fdl);
  const pre = document.createElement('pre'); pre.className = 'shmoo'; pre.textContent = text;
  d.append(sum, pre); box.append(d);
}
/* ⬇ FAILURES REPORT: everything that failed on this unit, in one download —
   the commands whose LAST Certify try failed (with why and when), and every red-flag
   ticket the bench holds for this resource (Send, Loop, Certify, recorder, plugin). */
const csvCell = v => { const t = String(v == null ? '' : v); return /[",\\n]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t; };
async function failuresReport() {
  const note = document.getElementById('failures-note');
  note.textContent = 'gathering…';
  let tickets = [];
  try {
    const b = await (await fetch('/api/os/captures/red-flags?limit=5000&resource=' + encodeURIComponent(Q.resource))).json();
    tickets = b.tickets || [];
  } catch (_) { note.textContent = 'the red-flag book did not answer — the report has the Certify failures only'; }
  const tries = Object.entries(CERT).filter(([, r]) => r && r.last && !NOT_FAILED.has(r.last))
    .map(([name, r]) => ({name, verdict: r.last, why: r.why || '', ts: r.ts || 0}))
    .sort((a, b) => a.name.localeCompare(b.name));
  const when = t => t ? new Date(t * 1000).toLocaleString() : '';
  const L = ['FAILURES REPORT · ' + Q.model + ' · ' + Q.resource, 'made ' + new Date().toLocaleString(), '',
             'COMMANDS WHOSE LAST CERTIFY TRY FAILED — ' + tries.length, ''];
  for (const t of tries) L.push(when(t.ts) + '  ' + t.name + '  ' + (MARK[t.verdict] || t.verdict) + '  ' + t.why);
  L.push('', 'RED-FLAG TICKETS FOR THIS RESOURCE — ' + tickets.length + ' (open first)', '');
  tickets.sort((a, b) => (a.status === 'open' ? 0 : 1) - (b.status === 'open' ? 0 : 1) || (b.last || 0) - (a.last || 0));
  for (const k of tickets) L.push('#' + k.id + '  ' + (k.status || '') + '  ' + when(k.last) + '  ' + k.kind + '  ' + k.command
                                  + '  ' + (k.count || 1) + 'x  ' + (k.elapsed_ms || 0) + ' ms  ' + (k.code || '') + '  ' + (k.why || ''));
  const csv = [['source', 'when', 'command', 'verdict_or_kind', 'count', 'elapsed_ms', 'code', 'status', 'why'].join(',')]
    .concat(tries.map(t => ['certify', when(t.ts), t.name, t.verdict, '', '', '', '', t.why].map(csvCell).join(',')))
    .concat(tickets.map(k => ['red-flag #' + k.id, when(k.last), k.command, k.kind, k.count || 1, k.elapsed_ms || 0,
                              k.code || '', k.status || '', k.why || ''].map(csvCell).join(','))).join('\\n');
  const stem = 'failures-' + Q.model + '-' + new Date().toISOString().slice(0, 19).replace(/[:T]/g, '');
  for (const [text, ext, type] of [[L.join('\\n'), '.txt', 'text/plain'], [csv, '.csv', 'text/csv']]) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], {type}));
    a.download = stem + ext; document.body.append(a); a.click(); a.remove();
  }
  note.textContent = tries.length + ' failed command' + (tries.length === 1 ? '' : 's') + ', ' + tickets.length + ' red-flag ticket' + (tickets.length === 1 ? '' : 's') + ' — downloaded .txt and .csv';
}
document.getElementById('failures-dl').onclick = failuresReport;
async function pastLogs() {
  const box = document.getElementById('cert-logs');
  if (!box) return;
  let b;
  try { b = await (await fetch('/api/instrument/certify/log?' + qs)).json(); } catch (_) { return; }
  box.textContent = '';
  if (!b.runs || !b.runs.length) return;
  box.append('Earlier runs on this unit: ');
  for (const r of b.runs) {
    const a = document.createElement('a'); a.href = '#';
    a.textContent = '#' + r.id + ' ' + new Date(r.started * 1000).toLocaleString();
    a.title = r.summary || '';
    const view = document.createElement('div');
    a.onclick = async ev => {
      ev.preventDefault();
      const run = await (await fetch('/api/instrument/certify/log?id=' + r.id)).json();
      run.id = r.id; showLog(view, run);
    };
    box.append(a, ' ', view);
  }
}
"""
