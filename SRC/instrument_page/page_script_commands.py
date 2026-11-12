# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The instrument page's script, part three: the command table — breakouts, rows, send all."""


SCRIPT_COMMANDS = """\
/* THE BREAKOUT of one command, as text: what it is, both spellings, then
   statement by statement — each mnemonic's long form beside its short form
   (the capitals are the short form, SCPI's rule), its parameters, and for a
   query what that answer is called — then the args, the returns and the
   notes. Everything the table knows about the command, on one hover. */
function mnemonic(node) {
  const m = node.match(/^([A-Za-z]+)(.*)$/);
  if (!m) return [node, ''];
  const [, letters, suffix] = m;
  const short = letters.replace(/[a-z]/g, '');
  /* All capitals (`STOP`, `SPAN`) is its own short form; no capitals is a
     spelling that does not say which letters are the short form. */
  if (!short) return [letters + suffix, '(no short form marked)'];
  return [letters + suffix, short === letters ? short + suffix + '  (same)' : short + suffix];
}
function statements(template) {
  return template.split(';').map(s => s.trim()).filter(Boolean);
}
function breakout(name, def) {
  const L = [];
  const long = def.scpi || def.command || name;
  const fast = def.scpi_fast || def.scpiFast;
  L.push(name + (def.verb ? '  ·  ' + def.verb.toUpperCase() : '')
    + (def.unverified ? '  ·  UNVERIFIED' : ''));
  if (def.description) L.push(def.description);
  L.push('');
  L.push('Long  ' + long);
  L.push('Fast  ' + (fast || '(same as long)'));
  const where = [def.subsystem && 'subsystem ' + def.subsystem,
                 def.group && def.group !== def.subsystem && 'group ' + def.group].filter(Boolean);
  if (where.length) L.push(where.join('  ·  '));

  const said = statements(long);
  const queries = said.filter(s => s.split(' ')[0].endsWith('?'));
  const r = def.returns || {};
  const named = Array.isArray(r.fields) && r.fields.length === queries.length ? r.fields : null;
  const answer = f => f.name + (f.type ? ' ' + f.type : '') + (f.unit ? ' ' + f.unit : '');
  L.push('');
  L.push(said.length + ' statement' + (said.length > 1 ? 's' : '') + ':');
  let q = 0;
  said.forEach((s, i) => {
    const gap = s.indexOf(' ');
    const header = gap < 0 ? s : s.slice(0, gap);
    const params = gap < 0 ? '' : s.slice(gap + 1).trim();
    const query = header.endsWith('?');
    let tail = '';
    if (query) {
      if (named) tail = '  ->  ' + answer(named[q]);
      else if (queries.length === 1 && r.type) tail = '  ->  ' + [r.type, r.unit].filter(Boolean).join(' ');
      q++;
    }
    L.push('  ' + (i + 1) + '. ' + s + (query ? '   (query)' : '   (command)') + tail);
    if (header.startsWith('*')) {
      L.push('       ' + header + '   IEEE 488.2 common command');
    } else {
      const nodes = header.replace(/^:/, '').replace(/[?]$/, '').split(':');
      const width = Math.max(...nodes.map(n => n.length));
      for (const n of nodes) {
        const [longForm, shortForm] = mnemonic(n);
        L.push('       ' + longForm.padEnd(width) + '   ' + shortForm);
      }
    }
    if (params) L.push('       parameters: ' + params.split(',').map(p => p.trim()).join(', '));
  });

  const args = def.args || [];
  const arg = def.arg || {};
  if (args.length || (arg.kind && arg.kind !== 'none')) {
    L.push('');
    L.push('Args: ' + (args.length ? args.join(', ') : '(none named)'));
    const about = [arg.kind && 'kind ' + arg.kind, arg.unit && 'unit ' + arg.unit,
                   arg.min !== undefined && 'min ' + arg.min, arg.max !== undefined && 'max ' + arg.max,
                   Array.isArray(arg.values) && 'values ' + arg.values.join(' | ')].filter(Boolean);
    if (about.length) L.push('      ' + about.join('  ·  '));
  }
  if (def.returns) {
    L.push('');
    L.push('Returns: ' + [r.count !== undefined && r.count + ' value' + (r.count === 1 ? '' : 's'),
                          r.type, r.unit, r.separator && 'separated by "' + r.separator + '"']
                         .filter(Boolean).join('  ·  '));
    if (Array.isArray(r.fields)) r.fields.forEach((f, i) => L.push('  ' + (i + 1) + '. ' + answer(f)));
  }
  if (def.mqtt && def.mqtt.topic) {
    L.push('');
    L.push('MQTT  ' + def.mqtt.topic);
    if (def.mqtt.reading_topic) L.push('Reads ' + def.mqtt.reading_topic);
  }
  if (def.notes) { L.push(''); L.push('Notes: ' + def.notes); }
  const box = document.createElement('pre');
  box.className = 'breakout';
  box.textContent = L.join('\\n');
  return box;
}
/* A command's variable inputs are its <placeholders>: `:CONF:VOLT:AC <range>,<resolution>`
   is the fixed text around two fields of their own. ONE field per NAME: a
   placeholder written twice (`TRACe<n>:COUNt …;TRACe<n>:STATe …`) is one
   value, and the fast spelling is filled from the same fields as the long. */
function commandRow(table, verb, name, def) {
  const template = def.scpi || def.command || name;
  const fastTemplate = def.scpi_fast || def.scpiFast || template;
  const tr = table.insertRow();
  tr.insertCell().textContent = def.description || name;
  const cell = tr.insertCell();
  cell.className = 'cmd';
  const fields = new Map();
  for (const piece of template.split(/(<[^>]+>)/)) {
    if (!piece) continue;
    const m = piece.match(/^<([^>]+)>$/);
    if (m && !fields.has(m[1])) {
      const input = document.createElement('input');
      input.placeholder = m[1] + (def.arg && def.arg.unit ? ' (' + def.arg.unit + ')' : '');
      input.size = Math.max(8, input.placeholder.length);
      cell.append(input); fields.set(m[1], input);
    } else if (m) {
      /* The same value again — shown by name, filled from the first field. */
      const text = document.createElement('span');
      text.className = 'again'; text.textContent = '<' + m[1] + '>';
      cell.append(text);
    } else {
      /* pre-wrap (td.cmd span), so the space SCPI puts between a header and
         its value is visible and not mistaken for a missing separator. */
      const text = document.createElement('span');
      /* `;` gets a break opportunity after it (a zero-width space in the
         DISPLAY only — the command is built from the template as written). */
      text.textContent = piece.replace(/;/g, ';​');
      cell.append(text);
    }
  }
  cell.append(breakout(name, def));
  /* A SCPI string is quoted on the wire: `:DISP:TEXT yo` is -148 "Character
     data not allowed", `:DISP:TEXT "yo"` is what the meter takes. Quote it
     here unless whoever typed it already did. */
  const quoted = def.arg && def.arg.kind === 'string';
  const value = input => {
    const v = input ? input.value.trim() : '';
    return quoted && v && !/^(".*"|'.*')$/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
  };
  const fill = t => t.split(/(<[^>]+>)/).map(piece => {
    const m = piece.match(/^<([^>]+)>$/);
    return m ? value(fields.get(m[1])) : piece;
  }).join('');
  const buildLong = () => fill(template);
  const buildFast = () => fill(fastTemplate);
  const sendFast = document.createElement('button'); sendFast.textContent = 'Send Fast';
  sendFast.title = fastTemplate === template ? 'no short spelling declared — sends the long form'
                                             : fastTemplate;
  const sendLong = document.createElement('button'); sendLong.textContent = 'Send Long';
  sendLong.title = template;
  const again = document.createElement('button'); again.textContent = 'Loop';
  const out = document.createElement('output');
  const rate = document.createElement('output');
  sendFast.onclick = () => send(buildFast(), out);
  sendLong.onclick = () => send(buildLong(), out);
  /* For the group's Send All: a row with a field left empty is skipped, not
     sent half-built — `:ACQ:COUNT ` with no value is an error on the box. */
  tr.fire = () => [...fields.values()].some(input => !input.value.trim())
    ? (out.textContent = 'skipped — fill in its value', Promise.resolve())
    : send(buildLong(), out);
  again.onclick = () => loop(buildLong, again, out, rate);
  const certify = document.createElement('button'); certify.textContent = 'Certify';
  certify.title = 'test ' + name + ' on this unit the GUI certificate\\'s way, over and over until Stop';
  tr.certName = name;
  tr.certState = document.createElement('output');
  tr.certifyTry = async () => {
    out.textContent = 'certifying…';
    const body = await certifyOnce(verb, name);
    if (body.steps) body.title = body.steps.join('\\n');
    if (body.tries) body.reply = (body.reply || '') + record(body.tries);
    if (!body.not_sent) learn(name, body);       // the unit went silent before the command: its mark stands
    out.textContent = body.disconnected ? DISCONNECTED(body) : shown(body); out.title = body.title || name;
    return body;
  };
  certify.onclick = () => loop(() => name, certify, out, rate, tr.certifyTry, 'Certify');
  ROWS.push(tr); table.certRows.push(tr);
  paint(tr);
  const buttons = tr.insertCell(); buttons.className = 'buttons';
  buttons.append(sendFast, ' ', sendLong, ' ', again, ' ', certify);
  tr.insertCell().append(tr.certState);
  tr.insertCell().append(out);
  tr.insertCell().append(rate);
}
/* SEND ALL, ONE GROUP. Every row in order, ONE AT A TIME — one instrument
   answers one ask at a time, and a burst would read as a page of timeouts.
   Each reply lands in its own row. Pressing it again while it runs stops it
   after the ask in flight. */
function sendAll(table) {
  const button = document.createElement('button'); button.textContent = 'SEND ALL';
  const progress = document.createElement('output');
  const bar = document.createElement('p'); bar.append(button, ' ', progress);
  let run = null;
  button.onclick = async () => {
    if (run) { run.stop = true; return; }
    const me = run = {stop: false};
    button.textContent = 'Stop'; button.classList.add('stop');
    const rows = [...table.rows];
    const t0 = performance.now();
    let n = 0;
    for (const tr of rows) {
      if (me.stop) break;
      progress.textContent = (n + 1) + ' of ' + rows.length + '…';
      await tr.fire();
      n++;
    }
    progress.textContent = (me.stop ? 'stopped after ' : 'sent ') + n + ' of ' + rows.length
      + ' in ' + ((performance.now() - t0) / 1000).toFixed(1) + ' s';
    button.textContent = 'SEND ALL'; button.classList.remove('stop');
    run = null;
  };
  return bar;
}
async function commands() {
  const box = document.getElementById('commands');
  if (!Q.model) { box.textContent = 'no model named'; return; }
  const r = await fetch('/api/instrument/api?model=' + encodeURIComponent(Q.model) +
                        '&family=' + encodeURIComponent(Q.family || ''));
  const api = await r.json();
  if (!api.endpoints) { box.textContent = api.error || 'no endpoints'; return; }
  try {
    const c = await (await fetch('/api/instrument/certify?' + qs)).json();
    CERT = c.commands || {};
    PANEL = c.panel || null;
    paintApproved();
  } catch (_) { CERT = {}; }
  box.textContent = '';
  for (const verb of Object.keys(api.endpoints)) {
    const h = document.createElement('h3'); h.textContent = verb; box.append(h);
    const table = document.createElement('table');
    table.certRows = [];
    for (const [name, def] of Object.entries(api.endpoints[verb])) commandRow(table, verb, name, def);
    const bar = sendAll(table);
    bar.append(' ', certifyAll(table.certRows, 'CERTIFY ALL', 'this group never tried', 'left'),
               ' ', certifyAll(table.certRows, 'RETRY FAILED', 'this group whose last try failed', 'failed'));
    box.append(bar, table);
  }
  summarise();
  pastLogs();
}
refresh(); setInterval(refresh, %(refresh_ms)d); commands();
</script>
</body></html>
"""
