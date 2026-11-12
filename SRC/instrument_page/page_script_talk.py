# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The instrument page's script, part one: asking the box — refresh, post, send, Loop, one Certify try."""


SCRIPT_TALK = """\
const Q = %(query)s;
const qs = new URLSearchParams(Q).toString();
async function refresh() {
  try {
    const r = await fetch('/api/instrument/status?' + qs);
    document.getElementById('status').textContent = JSON.stringify(await r.json(), null, 2);
  } catch (e) { document.getElementById('status').textContent = String(e); }
}
/* Every answer carries its HTTP status and how long it took, so an error can
   be told apart: a 504 after 3 s is the instrument silent, a 404 in 1 s is the
   box missing from the bus, a 502 is the broker, a non-JSON page the gateway. */
async function post(command) {
  const t = performance.now();
  let body, status = 0;
  try {
    const r = await fetch('/api/instrument/send', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model, command})});
    status = r.status;
    /* Not JSON is the gateway's own error page: the OS API behind it is down
       or restarting. Say that, with the status, rather than a parse error. */
    const text = await r.text();
    try { body = JSON.parse(text); }
    catch (_) { body = {error: 'the OS API did not answer (restarting?)'}; }
  } catch (e) { body = {error: String(e)}; }
  body.status = status;
  body.ms = Math.round(performance.now() - t);
  return body;
}
/* A failure the VISA agent diagnosed says how many in a row: the reason is in
   the error text itself (the instrument's own error queue), the streak is not,
   so the loop's tally keeps one row per cause. */
const streak = body => body.failures_in_row > 1 ? ' · ' + body.failures_in_row + ' in a row' : '';
const shown = body => body.error
  ? 'ERROR ' + body.error + ' (HTTP ' + body.status + ', ' + body.ms + ' ms)' + streak(body)
  : body.block
    ? body.block.format + (IMAGES[body.block.format] ? ' image' : '') + ' · '
      + body.block.bytes.toLocaleString() + ' bytes · ' + (body.ms / 1000).toFixed(1) + ' s'
    : (body.reply ?? 'sent');
/* A binary block the browser can draw is drawn: a screen dump is a picture. */
const IMAGES = {bmp: 'image/bmp', png: 'image/png', jpeg: 'image/jpeg', gif: 'image/gif'};
/* The answer is written into `out`, the cell right beside the button pressed.
   Blocking: nothing else is sent from this page's button until it answers. */
async function send(command, out) {
  out.textContent = '…';
  const body = await post(command);
  out.textContent = shown(body);
  out.title = command;
  const type = body.block && IMAGES[body.block.format];
  if (type) {
    const img = document.createElement('img');
    img.src = 'data:' + type + ';base64,' + body.block.base64;
    img.style.display = 'block'; img.style.maxWidth = '640px';
    out.append(img);
  }
}
/* ONE LOOP AT A TIME. Pressing Loop anywhere stops whichever loop is running
   and waits for its last ask to come back before starting, so two loops never
   share the instrument; pressing the running loop's own button just stops it.
   The rate is completed round trips per second since the loop started.

   ERRORS ARE KEPT, NOT JUST COUNTED: tallied by message (with HTTP status),
   each with how many, when last, and how long it took — listed under the rate
   and still there after Stop, until that row loops again. */
let LOOP = null;
async function loop(build, button, out, rate, ask = post, label = 'Loop') {
  const was = LOOP;
  if (was) { was.stop = true; await was.done; if (was.button === button) return; }
  const me = {stop: false, button};
  let finish; me.done = new Promise(r => { finish = r; });
  LOOP = me; button.textContent = 'Stop'; button.classList.add('stop');
  let n = 0, errors = 0;
  const tally = new Map();
  rate.textContent = '';
  const line = document.createElement('span');
  const details = document.createElement('details');
  const summary = document.createElement('summary');
  const list = document.createElement('ul');
  details.append(summary, list);
  rate.append(line);
  const t0 = performance.now();
  while (!me.stop) {
    const command = build();
    const body = await ask(command);
    n++;
    if (body.error) {
      errors++;
      const key = 'HTTP ' + body.status + ' — ' + body.error;
      const seen = tally.get(key) || {n: 0};
      seen.n++; seen.last = new Date().toLocaleTimeString(); seen.ms = body.ms; seen.command = command;
      tally.set(key, seen);
      if (!details.isConnected) rate.append(details);
      summary.textContent = errors + ' errors — ' + tally.size + ' kind' + (tally.size > 1 ? 's' : '');
      list.textContent = '';
      for (const [k, v] of [...tally].sort((a, b) => b[1].n - a[1].n)) {
        const li = document.createElement('li');
        li.textContent = v.n + ' × ' + k + ' · last ' + v.last + ' after ' + v.ms + ' ms · ' + v.command;
        list.append(li);
      }
    }
    out.textContent = shown(body); out.title = body.title || command;
    if (body.disconnected) { me.stop = true; out.textContent = DISCONNECTED(body); }
    const secs = (performance.now() - t0) / 1000;
    line.textContent = n + ' in ' + secs.toFixed(1) + ' s · ' + (n / secs).toFixed(2) + '/s'
      + ' · last ' + body.ms + ' ms' + (errors ? ' · ' + errors + ' errors' : '');
  }
  button.textContent = label; button.classList.remove('stop');
  if (LOOP === me) LOOP = null;
  finish();
}
document.getElementById('raw').onsubmit = e => {
  e.preventDefault();
  send(document.getElementById('cmd').value, document.getElementById('reply'));
};
document.getElementById('raw-loop').onclick = e => loop(
  () => document.getElementById('cmd').value, e.target,
  document.getElementById('reply'), document.getElementById('raw-rate'));
/* CERTIFY: one try of the GUI certificate's own test of this command, on this
   unit — a get asked alone and parsed as the SDK says, a set taken to the
   unit's own MIN and MAX and read back and put back, a do only if it is on the
   allowlist, the error queue at 0 after. Asked over and over (one loop at a
   time, like Loop) until Stop; a failing try is tallied by its cause, and the
   unit's record of every try it has had shows beside the rate. */
/* OUTPUTS MAY SWITCH ON — the owner's word, ticked by hand, that nothing is connected
   to this unit. Without it certify_command withholds an output/input state's ON values
   (gui_certificate OUTPUT_STATE, ON_WORDS), so OUTPut can only ever be "— withheld".
   Unticked on every page load: never remembered, never defaulted on. */
const OUTPUTS = document.createElement('input');
OUTPUTS.type = 'checkbox'; OUTPUTS.id = 'allow-outputs'; OUTPUTS.checked = false;
const outputsAllowed = () => OUTPUTS.checked;
const OUTPUTS_SAID = a => a ? 'outputs: allowed to switch on (nothing connected)' : 'outputs: kept off — switching on withheld';
async function certifyOnce(verb, name) {
  const t = performance.now();
  const allow = outputsAllowed();
  let body, status = 0;
  try {
    const r = await fetch('/api/instrument/certify', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model,
                            family: Q.family, verb, command: name, allow_outputs: allow})});
    status = r.status;
    const text = await r.text();
    try { body = JSON.parse(text); }
    catch (_) { body = {error: 'the OS API did not answer (restarting?)'}; }
  } catch (e) { body = {error: String(e)}; }
  body.status = status;
  body.ms = Math.round(performance.now() - t);
  if (body.allow_outputs == null) body.allow_outputs = allow;
  return body;
}
/* HUNG IS DISCONNECTED: a try the unit never answered closes its link, and
   whatever was asking it — a Certify loop, a CERTIFY ALL — stops. */
const DISCONNECTED = body => '⏏ disconnected — ' + (body.why || 'no answer') + ' · press Certify to reconnect';
const record = tries => tries ? ' · on record: ' + Object.entries(tries).map(([k, v]) => v + ' ' + k).join(', ') : '';
/* THE CERTIFICATE STATUS. Every command's latest try on this unit and how many
   of each verdict it has had, read once when the page opens and kept current by
   every try after. A command is CERTIFIED while its latest try passed.
   THE SAME MODEL SHARES: a command this unit was never tried on shows the latest
   result of another unit of the same model (rec.inherited), and counts the same;
   this unit's first try of its own replaces it. */
const FROM = rec => rec.inherited ? ' (on ' + (rec.inherited.resource || rec.inherited.serial) + ')' : '';
let CERT = {};
"""
