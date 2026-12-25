'use strict';
// Draws what /api/view worked out. Listing text goes in as text nodes only, so it can never run as page code.

const NEW_VISIT_AFTER = 30 * 60 * 1000;
const FIRST_QUESTIONS = 3;
const NO_FILTERS = { show: 'all', model: '', powertrain: '', price: '' };
const SHOW = {
  all: ['Every car', () => true],
  decide: ['Needs your decision', (car) => view.queue.some((item) => item.vin === car.vin)],
  unsure: ['Must-have not confirmed', (car) => car.must_have_line && car.must_have_line.tone !== 'pass'],
  recheck: ['Recheck due', (car) => car.seen.due],
  changed: ['Changed since your last visit', (car) => car.changed],
  hold: ['On hold', (car) => Boolean(car.answer) && car.answer.decision === 'hold'],
};
const CHANGE_WORDS = {
  new_car: ['new car', 'new cars'], price_cut: ['price cut', 'price cuts'], price_rise: ['price rise', 'price rises'],
  price_added: ['price added', 'prices added'], price_removed: ['price removed', 'prices removed'],
  conflict: ['disagreement found', 'disagreements found'], gone: ['listing gone', 'listings gone'],
  back: ['listing back', 'listings back'], updated: ['other car updated', 'other cars updated'],
};
const TABS = { cars: 'Cars', compare: 'Compare', dealers: 'Dealers', changes: 'Changes' };
const MARKS = { pass: ['✓', 'ok'], fail: ['✗', 'warn'], open: ['?', 'warn'], unknown: ['?', 'warn'], disputed: ['?', 'warn'] };
const DEMO_FILE = (document.querySelector('meta[name="car-search-demo"]') || {}).content || '';
const DEMO_ACTIONS_KEY = 'demo-actions';
const DECISION_LOG_TEXT = {
  approve: ['You approved a car', 'Approved'],
  hold: ['You put a car on hold', 'On hold'],
  reject: ['You rejected a car', 'Rejected'],
  more_evidence: ['You asked for more evidence', 'More evidence asked for'],
};

let view = null;
let allQuestions = false;
let busy = false;
let filters = { ...NO_FILTERS };
let said = null;
let drawn = null;
const drafts = {};

const $ = (id) => document.getElementById(id);

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.className = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false && child !== ''));
  return node;
}

const money = (value) => '$' + Math.round(value).toLocaleString('en-US');
const count = (number, one, many) => number.toLocaleString('en-US') + ' ' + (number === 1 ? one : many);
const clock = (value) => new Date(value).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
const exact = (value) => new Date(value).toLocaleString('en-US',
  { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
const day = (value) => new Date(value).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
const outside = (url, text) => el('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, text);

// Browser storage can be blocked or full. The page then works the same, but forgets its filters and last visit.
// On the static public demo, every write stays in sessionStorage so nothing leaves this browser tab.
const storageArea = () => (DEMO_FILE ? sessionStorage : localStorage);
function remembered(key) {
  try { return JSON.parse(storageArea().getItem('car-search:' + key)) || {}; } catch (error) { return {}; }
}
function remember(key, value) {
  try { storageArea().setItem('car-search:' + key, JSON.stringify(value)); } catch (error) { /* see above */ }
}

function demoActions() {
  const saved = remembered(DEMO_ACTIONS_KEY);
  return Array.isArray(saved.items) ? saved.items : [];
}

function saveDemoAction(action) {
  remember(DEMO_ACTIONS_KEY, { items: [...demoActions(), action] });
}

function bumpTable(data, key) {
  const row = (data.tables || []).find((one) => one.key === key);
  if (row) row.count += 1;
}

function applyDemoActions(base) {
  const data = JSON.parse(JSON.stringify(base));
  for (const action of demoActions()) {
    const { kind, body, at } = action;
    const car = data.cars.find((one) => one.vin === body.entity_id);
    if (!car) continue;
    if (kind === 'decision') {
      const before = car.answer ? (DECISION_LOG_TEXT[car.answer.decision] || ['', 'No answer yet'])[1] : 'No answer yet';
      const [what, after] = DECISION_LOG_TEXT[body.decision] || ['Decision saved', body.decision];
      car.answer = { decision: body.decision, gate: body.gate, at, note: body.note || '', origin: 'browser tab' };
      car.decisions.unshift({ text: `${after} (${car.step.label.toLowerCase()})`, detail: '', note: body.note || '', at, origin: 'browser tab' });
      data.queue = data.queue.filter((item) => !(item.vin === car.vin && (item.kind === 'step' || item.field === String(body.gate).replace(/^conflict:/, ''))));
      data.log.unshift({
        what, before, after, note: body.note || null, at, ago: 'just now', name: car.name, vin: car.vin,
        sources: [{ name: 'Your decision, in this browser tab', url: null }], routine: false,
      });
      bumpTable(data, 'decisions');
      bumpTable(data, 'changes');
      if (body.decision === 'more_evidence') bumpTable(data, 'research_requests');
    } else if (kind === 'settle') {
      const conflict = car.conflicts.find((one) => one.field === body.field);
      const chosen = conflict && conflict.options.find((opt) => opt.value === body.value);
      if (!conflict || !chosen) continue;
      const before = conflict.options.map((opt) => `${opt.text} (${opt.source || 'Unnamed source'})`).join(', ');
      car.conflicts = car.conflicts.filter((one) => one.field !== body.field);
      car.tags = car.tags.filter((tag) => tag.text !== 'Sources disagree');
      const check = car.must_haves.find((item) => item.field === body.field);
      if (check) {
        const val = String(chosen.value).toUpperCase();
        check.result = val === 'AWD' || val === '4WD' ? 'pass' : val === 'FWD' || val === 'RWD' ? 'fail' : 'unknown';
      }
      const own = car.must_haves.filter((item) => item.own);
      const failed = own.filter((item) => item.result === 'fail');
      const open = own.filter((item) => item.result !== 'pass' && item.result !== 'fail');
      if (failed.length) {
        car.must_have_line = { tone: 'fail', text: failed[0].bad };
        car.blocks = [`It fails a must-have: ${failed[0].label}.`];
        car.can_approve = false;
      } else if (open.length) {
        car.must_have_line = { tone: 'open', text: `${open[0].label} not confirmed` };
        car.blocks = [`Not confirmed yet: ${open[0].label}.`];
        car.can_approve = false;
      } else {
        car.must_have_line = { tone: 'pass', text: own.length === 1 ? own[0].label : 'All must-haves pass' };
        car.blocks = car.blocks.filter((text) => !text.startsWith('Sources disagree about:'));
        car.can_approve = car.blocks.length === 0 && !car.gone && car.group !== 'aside';
      }
      car.open_facts = car.open_facts.filter((text) => !text.startsWith(conflict.label + ':'));
      const factRow = car.facts.find((one) => one.key === 'must_haves');
      if (factRow && car.must_have_line) {
        factRow.text = car.must_have_line.text;
        factRow.tone = car.must_have_line.tone;
        factRow.missing = false;
      }
      data.queue = data.queue.filter((item) => !(item.vin === car.vin && item.kind === 'conflict' && item.field === body.field));
      if (!car.conflicts.length && car.can_approve && !car.seen.due && car.group !== 'aside' && !car.answer) {
        data.queue.push({
          vin: car.vin, name: car.name, kind: 'step', step: car.step.key,
          question: car.step.question, why: car.summary || '',
        });
      }
      car.decisions.unshift({
        text: `You settled ${conflict.label.toLowerCase()}`, detail: `${before} -> ${chosen.text}`, note: '', at, origin: 'browser tab',
      });
      data.log.unshift({
        what: 'You settled a disagreement', before, after: chosen.text, note: null, at, ago: 'just now',
        name: car.name, vin: car.vin, sources: [{ name: 'Your decision, in this browser tab', url: null }], routine: false,
      });
      bumpTable(data, 'decisions');
      bumpTable(data, 'changes');
    } else if (kind === 'note') {
      const text = String(body.note || '').trim();
      if (!text) continue;
      car.notes.unshift({ note: text, timestamp: at, origin: 'browser tab' });
      data.log.unshift({
        what: 'Note added', before: 'Not on record', after: text, note: null, at, ago: 'just now',
        name: car.name, vin: car.vin, sources: [{ name: 'Your note', url: null }], routine: false,
      });
      bumpTable(data, 'notes');
      bumpTable(data, 'changes');
    }
  }
  if (!data.queue.length && !data.queue_empty) {
    data.queue_empty = 'Every waiting question is answered in this browser tab.';
  }
  return data;
}

function demoPrompt(car, note) {
  const scope = `${car.name} (${car.vin})${note ? ': ' + note : ''}`;
  return `Refresh car research for: ${scope}. Read the saved workflow and current database; `
    + 'respect approved gates, research changed evidence only, retain source links and timestamps, '
    + 'and import verified findings. This saved request has not started any agents.';
}

async function askStaticDemo(path, body) {
  if (!body) {
    let reply;
    try {
      reply = await fetch(DEMO_FILE, { cache: 'no-store' });
    } catch (error) {
      throw new Error('Could not load the saved demo copy. Reload the page to try again.');
    }
    if (!reply.ok) throw new Error('Could not load the saved demo copy.');
    return applyDemoActions(await reply.json());
  }
  const at = new Date().toISOString();
  const route = path.split('?')[0];
  const car = view && view.cars.find((one) => one.vin === body.entity_id);
  if (!car) throw new Error('No saved car has this VIN.');
  if (route === '/api/decision') {
    if (body.decision === 'approve' && (!car.can_approve || car.blocks.length)) {
      throw new Error('Not approved. ' + car.blocks.join(' '));
    }
    saveDemoAction({ kind: 'decision', body, at });
    if (body.decision === 'more_evidence') {
      return { ...body, timestamp: at, request: { prompt: demoPrompt(car, body.note || '') } };
    }
    return { ...body, timestamp: at };
  }
  if (route === '/api/settle') {
    const conflict = car.conflicts.find((one) => one.field === body.field);
    if (!conflict) throw new Error('There is no open disagreement about ' + body.field + ' for this car');
    saveDemoAction({ kind: 'settle', body, at });
    return { ...body, timestamp: at };
  }
  if (route === '/api/note') {
    if (!String(body.note || '').trim()) throw new Error('Write a note before saving.');
    saveDemoAction({ kind: 'note', body, at });
    return { ...body, timestamp: at };
  }
  throw new Error('This action is not available in the public demo.');
}

// The demo and a real search share one address, so each keeps its own filters, and a new demo starts clean.
const filterKey = () => (view.demo ? 'demo' : 'real');
function saveFilters() {
  remember(filterKey(), { run: view.demo || null, filters, picks });
}

async function ask(path, body) {
  if (DEMO_FILE) return askStaticDemo(path, body);
  const options = body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  let reply;
  try {
    reply = await fetch(path, options);
  } catch (error) {
    throw new Error('Could not reach the service. Check that python3 service/server.py is still running, then press Reload.');
  }
  const result = await reply.json();
  if (!reply.ok) throw new Error(result.error || 'The service refused this request.');
  return result;
}

async function load() {
  const visit = remembered('visit');
  const opened = Date.now();
  const since = visit.last && opened - visit.last > NEW_VISIT_AFTER ? new Date(visit.last).toISOString() : visit.since;
  const query = new URLSearchParams();
  if (since) query.set('since', since);
  if (view) query.set('loaded', view.now);
  const first = !view;
  view = await ask('/api/view?' + query);
  if (!view.demo) remember('visit', { since: since || null, last: opened });
  if (first) {
    const kept = remembered(filterKey());
    if ((kept.run || null) === (view.demo || null)) {
      filters = { ...NO_FILTERS, ...kept.filters };
      picks = Array.isArray(kept.picks) ? kept.picks : null;
    }
  }
  $('problem').hidden = true;
  draw();
}

async function attempt(work) {
  if (busy) return;
  busy = true;
  try {
    await work();
  } catch (error) {
    $('problem').textContent = error.message;
    $('problem').hidden = false;
    $('problem').scrollIntoView({ block: 'nearest' });
  } finally {
    busy = false;
  }
}

function reload() {
  return attempt(async () => {
    const before = view && view.now;
    said = null;
    await load();
    const changes = view.since_load || [];
    const text = DEMO_FILE
      ? 'This public demo uses a saved copy of the invented cars. Your clicks stay only in this browser tab.'
      : changes.length ? `Since ${clock(before)}: ${summarize(changes)}. ` + changes.map(changeText).join('. ') + '.'
      : before ? `Nothing new was saved since ${clock(before)}.` : '';
    $('said').replaceChildren(text ? el('div', { class: 'saved' }, el('p', {}, DEMO_FILE ? `Reloaded. ${text}` : `Reloaded at ${clock(view.now)}. ${text}`),
      el('p', { class: 'mut' }, 'Reload shows saved findings only. It does not search for new ones.')) : '');
  });
}

// ---- Decisions ----

async function save(path, body, words, place) {
  await attempt(async () => {
    const result = await ask(path, { origin: 'dashboard', ...body });
    said = { place, words, prompt: result.request && result.request.prompt };
    delete drafts['reason:' + body.entity_id];
    await load();
    const message = document.querySelector('[data-said]');
    if (message) message.focus();
  });
}

function decide(car, decision, gate, place) {
  const words = {
    approve: `Saved: approved ${car.name} for "${car.step.label.toLowerCase()}". No one was contacted.`,
    hold: `Saved: ${car.name} is on hold.`,
    reject: `Saved: you rejected ${car.name}. You can change this in its details.`,
    more_evidence: `Saved: more evidence asked for on ${car.name}. Nobody has started on it. Give this request to your agent:`,
  };
  return save('/api/decision', { entity_id: car.vin, decision, gate, note: place === 'panel' ? drafts['reason:' + car.vin] || '' : '' },
    words[decision], place);
}

function settle(car, conflict, option, place) {
  return save('/api/settle', {
    entity_id: car.vin, field: conflict.field, value: option.value, shown: conflict.options.map((item) => item.value),
  }, `Saved: ${conflict.label} is ${option.text} for ${car.name}. Every source's answer stays in its history.`, place);
}

function saidIn(place) {
  if (!said || said.place !== place) return null;
  const prompt = said.prompt && el('pre', {}, said.prompt);
  return el('div', { class: 'saved', tabindex: '-1', 'data-said': true }, el('p', {}, said.words), prompt,
    prompt && el('button', { class: 'btn', type: 'button', 'data-key': 'copy', onclick: (event) => copy(event.target, prompt) }, 'Copy request'));
}

async function copy(button, source) {
  try {
    await navigator.clipboard.writeText(source.textContent);
    button.textContent = 'Copied';
  } catch (error) {
    getSelection().selectAllChildren(source);
    button.textContent = 'Selected. Press Ctrl or Command and C';
  }
}

function decisionButtons(car, place) {
  const button = (decision, text, style) => el('button', {
    class: 'btn ' + style, type: 'button', 'data-key': `${place}:${decision}:${car.vin}`,
    'aria-label': `${text}: ${car.name}`, disabled: decision === 'approve' && !car.can_approve,
    onclick: () => decide(car, decision, car.step.key, place),
  }, text);
  return el('div', { class: 'buttons' }, button('approve', 'Approve', 'main'), button('more_evidence', 'More evidence', ''),
    button('hold', 'Hold', 'quiet'), button('reject', 'Reject', 'quiet'));
}

function conflictButtons(car, conflict, place) {
  return el('div', { class: 'buttons' }, conflict.options.map((option, index) => el('button', {
    class: 'btn', type: 'button', 'data-key': `${place}:pick:${car.vin}:${conflict.field}:${index}`,
    'aria-label': `${option.source || 'Unnamed source'} is right, ${option.text}: ${car.name}`,
    onclick: () => settle(car, conflict, option, place),
  }, `${option.source || 'Unnamed source'}: ${option.text}`)),
  el('button', {
    class: 'btn', type: 'button', 'data-key': `${place}:ask:${car.vin}:${conflict.field}`,
    'aria-label': `More evidence: ${car.name}`,
    onclick: () => decide(car, 'more_evidence', 'conflict:' + conflict.field, place),
  }, 'More evidence'));
}

// ---- The page ----

function tabNow() {
  const name = location.hash.slice(1);
  return Object.keys(TABS).includes(name) ? name : 'cars';
}

function draw() {
  const tab = tabNow();
  const active = document.activeElement;
  const key = active && active.dataset ? active.dataset.key : null;
  const caret = key && 'selectionStart' in active ? [active.selectionStart, active.selectionEnd] : null;
  const scrolled = $('panel').scrollTop;
  const unfolded = [...document.querySelectorAll('details[open] > summary[data-key]')].map((node) => node.dataset.key);

  $('demo').hidden = !view.demo;
  if (DEMO_FILE) {
    $('demo').replaceChildren(el('b', {}, 'Demo.'), ' Every car, dealer, price and link here is invented. Clicks stay only in this browser tab.');
  }
  document.documentElement.style.setProperty('--banner', $('demo').offsetHeight + 'px');
  $('times').replaceChildren(view.last_research_at
    ? el('time', { datetime: view.last_research_at, title: exact(view.last_research_at) }, `Findings from ${view.last_research_ago}`)
    : 'No findings yet', el('span', { class: 'loaded' }, `Loaded at ${clock(view.now)}`));
  document.body.dataset.tab = drawn = tab;
  for (const name of Object.keys(TABS)) $('tab-' + name).hidden = name !== tab;
  for (const link of document.querySelectorAll('nav a')) {
    if ((link.hash.slice(1) || 'cars') === tab) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  }
  document.title = `${view.demo ? 'Demo: ' : ''}${tab === 'cars' ? '' : TABS[tab] + ' · '}Car search`;
  if (tab === 'cars') drawCars();
  if (tab === 'compare') drawCompare();
  if (tab === 'dealers') drawDealers();
  if (tab === 'changes') drawChanges();
  drawDownloads();

  for (const node of document.querySelectorAll('details > summary[data-key]')) {
    if (unfolded.includes(node.dataset.key)) node.parentElement.open = true;
  }
  $('panel').scrollTop = scrolled;
  // Redrawing replaces the control in use, so the keyboard would otherwise start again from the top of the page.
  const again = key && document.querySelector(`[data-key="${CSS.escape(key)}"]`);
  if (again && again !== document.activeElement) {
    again.focus({ preventScroll: true });
    if (caret && caret[0] !== null && 'setSelectionRange' in again) again.setSelectionRange(...caret);
  }
}

function drawCars() {
  drawQueue();
  drawSince();
  drawFilters();
  drawList();
  drawPanel();
}

function drawQueue() {
  const total = view.queue.length + view.queue_later;
  const shown = allQuestions ? view.queue : view.queue.slice(0, FIRST_QUESTIONS);
  $('queue').hidden = !view.cars.length;
  $('queue').replaceChildren(...[
    saidIn('queue'),
    el('h2', { id: 'queue-title' }, total ? count(total, 'decision for you', 'decisions for you') : 'Nothing needs your answer'),
    view.queue_empty && el('p', { class: 'mut' }, view.queue_empty),
    shown.length > 0 && el('ul', { class: 'questions' }, shown.map(drawQuestion)),
    view.queue.length > shown.length && el('button', {
      class: 'btn more', type: 'button', onclick: () => { allQuestions = true; draw(); },
    }, `Show ${view.queue.length - shown.length} more`),
    view.queue_later > 0 && el('p', { class: 'mut more' }, `${count(view.queue_later, 'more car waits', 'more cars wait')} behind these.`),
  ].filter(Boolean));
}

function drawQuestion(item) {
  const car = view.cars.find((one) => one.vin === item.vin);
  const conflict = item.kind === 'conflict' && car.conflicts.find((one) => one.field === item.field);
  return el('li', { class: 'question' },
    el('div', {}, el('h3', {}, item.question), carLink(car, 'queue'), el('p', { class: 'mut words' }, item.why)),
    conflict ? conflictButtons(car, conflict, 'queue') : decisionButtons(car, 'queue'));
}

function carLink(car, place, style) {
  return el('a', { class: style, href: '#car=' + car.vin, 'data-key': `${place}:open:${car.vin}` }, car.name);
}

function summarize(changes) {
  const kinds = Object.keys(CHANGE_WORDS).filter((kind) => changes.some((item) => item.kind === kind));
  return kinds.map((kind) => count(changes.filter((item) => item.kind === kind).length, ...CHANGE_WORDS[kind])).join(', ');
}

const changeText = (item) => `${item.name}: ${item.text}`;

function drawSince() {
  const changes = view.since.changes;
  $('since').hidden = !view.cars.length;
  const when = view.since.first_visit ? 'In the last 7 days:' : 'Since your last visit:';
  $('since').replaceChildren(el('p', {}, el('b', {}, when), ' ', changes.length ? summarize(changes) + '.' : 'nothing new.'),
    changes.length ? el('details', {}, el('summary', { 'data-key': 'since' }, 'Which cars'),
      el('ul', {}, changes.map((item) => el('li', {}, carLink(item, 'since'), `: ${item.text}, `,
        el('span', { class: 'mut' }, exact(item.at)))))) : '');
}

function drawFilters() {
  $('filters').hidden = !view.cars.length;
  const change = (name) => (event) => { filters[name] = event.target.value; saveFilters(); drawList(); drawFilterNotes(); };
  const choice = (name, label, options) => el('label', {}, label, el('select', { 'data-key': 'filter:' + name, onchange: change(name) },
    options.map(([value, text]) => el('option', { value, selected: value === filters[name] }, text))));
  // A saved choice stays listed when no car has it any more, so the filter in force is always visible.
  const values = (key, name) => [...new Set([...view.cars.map((car) => car[key]), filters[name]])].filter(Boolean).sort()
    .map((value) => [String(value), String(value)]);
  $('filters').replaceChildren(el('div', { class: 'controls' },
    choice('show', 'Show', Object.entries(SHOW).map(([value, [text]]) => [value, text])),
    choice('model', 'Model', [['', 'Every model'], ...values('make_model', 'model')]),
    choice('powertrain', 'Powertrain', [['', 'Every powertrain'], ...values('powertrain', 'powertrain')]),
    el('label', {}, 'Asking price up to', el('input', {
      type: 'number', min: '0', step: '500', inputmode: 'numeric', placeholder: 'Any', value: filters.price,
      'data-key': 'filter:price', oninput: change('price'),
    }))), el('p', { class: 'mut more', id: 'filter-notes', role: 'status' }));
  drawFilterNotes();
}

const filtering = () => Object.keys(NO_FILTERS).some((key) => filters[key] !== NO_FILTERS[key]);

function matches(car) {
  const top = parseFloat(filters.price);
  return (SHOW[filters.show] || SHOW.all)[1](car)
    && (!filters.model || String(car.make_model) === filters.model)
    && (!filters.powertrain || String(car.powertrain) === filters.powertrain)
    && (!(top > 0) || car.prices.asking.value === null || car.prices.asking.value <= top);
}

function drawFilterNotes() {
  const shown = view.cars.filter(matches).length;
  const due = view.cars.filter((car) => car.seen.due).length;
  const rechecks = [due && count(due, 'car', 'cars'), view.dealers.due && count(view.dealers.due, 'dealer', 'dealers')].filter(Boolean);
  $('filter-notes').replaceChildren(...[
    filtering() ? `Showing ${shown} of ${count(view.cars.length, 'car', 'cars')}. ` : `${count(view.cars.length, 'car', 'cars')}. `,
    parseFloat(filters.price) > 0 ? 'Cars with no price stay in the list. ' : '',
    rechecks.length ? `Recheck due: ${rechecks.join(' and ')}. ` : '',
    filtering() ? el('button', { class: 'linkish', type: 'button', onclick: clearFilters }, 'Clear filters') : '',
  ].filter(Boolean));
}

function clearFilters() {
  filters = { ...NO_FILTERS };
  saveFilters();
  draw();
  const first = document.querySelector('[data-key="filter:show"]');
  if (first) first.focus();
}

function drawList() {
  if (!view.cars.length) {
    $('list').replaceChildren(el('h2', {}, 'No cars yet'), el('p', { class: 'verdict' }, view.empty));
    return;
  }
  const open = openVin();
  const groups = view.groups.map((group) => {
    const cars = group.cars.map((vin) => view.cars.find((car) => car.vin === vin)).filter(matches);
    if (!cars.length && filtering()) return null;
    const about = [String(cars.length), group.note].filter(Boolean).join(' · ');
    return el('section', { class: 'group' }, el('h2', {}, group.title, ' ', el('span', { class: 'mut' }, about)),
      cars.length ? el('ul', {}, cars.map((car) => drawCar(car, group.key, car.vin === open))) : el('p', { class: 'none' }, group.empty));
  }).filter(Boolean);
  $('list').replaceChildren(...groups.length ? groups
    : [el('section', { class: 'group' }, el('h2', {}, 'No car matches these filters'),
      el('p', { class: 'none' }, `${count(view.cars.length, 'car is', 'cars are')} hidden. Clear the filters to see every car.`))]);
}

function drawCar(car, group, open) {
  const cut = car.prices.changes[car.prices.changes.length - 1];
  const owners = car.owners ? count(car.owners, 'owner', 'owners') : 'owners unknown';
  const miles = car.mileage ? car.mileage.toLocaleString('en-US') + ' miles' : 'mileage unknown';
  return el('li', {
    class: 'car' + (open ? ' on' : '') + (group === 'aside' ? ' aside' : ''),
    onclick: (event) => { if (!event.target.closest('a') && !String(getSelection())) location.hash = 'car=' + car.vin; },
  },
  el('div', { class: 'c1' }, el('a', {
    class: 'name words', href: '#car=' + car.vin, 'data-key': 'list:open:' + car.vin, 'aria-current': open && 'true',
  }, car.name), el('span', { class: 'mut words' }, [car.trim, miles, owners].filter(Boolean).join(' · '))),
  el('div', { class: 'c2' }, el('span', { class: 'price' }, car.prices.asking.value ? money(car.prices.asking.value) : 'No price listed'),
    cut && cut.current === car.prices.asking.value && el('span', { class: 'mut' }, 'was ' + money(cut.previous))),
  el('div', { class: 'c3' }, drawScore(car)),
  el('div', { class: 'c4' }, car.must_have_line && mark(car.must_have_line.tone, car.must_have_line.text, 'must'),
    el('span', { class: 'mut words' }, car.key_concern)),
  el('div', { class: 'c5' }, car.tags.map((tag) => [el('span', { class: 'tag ' + tag.tone }, tag.text), tag.note && el('span', { class: 'mut' }, tag.note)]),
    el('span', { class: 'mut' }, car.seen.at ? 'Seen ' + car.seen.ago : 'Last seen: not recorded')));
}

function mark(tone, text, style) {
  const [sign, color] = MARKS[tone];
  return el('span', { class: `${color} ${style || ''}` }, sign + ' ' + text);
}

function drawScore(car, big) {
  const score = car.score;
  const box = (...children) => el('div', { class: 'score' + (big ? ' big' : '') }, children);
  if (!score) return box(el('p', { class: 'warn' }, car.score_problem || 'Not scored yet'));
  const total = Object.values(view.rubric).reduce((sum, points) => sum + points, 0);
  const parts = [['got', score.earned], ['lost', score.checkable - score.earned], ['unchecked', total - score.checkable]];
  return box(el('div', { class: 'top' }, el('b', {}, score.checkable ? `${score.earned} of ${score.checkable}` : 'Not scored yet'),
    el('span', { class: 'mut' }, score.coverage + '% checked')),
  el('div', { class: 'meter', 'aria-hidden': 'true' }, parts.filter(([, points]) => points > 0).map(([name, points]) => {
    const bar = el('i', { class: name });
    bar.style.flex = String(points);
    return bar;
  })), el('p', { class: 'mut' }, 'Could still reach ' + score.max));
}

// ---- One car ----

const openVin = () => (location.hash.startsWith('#car=') ? decodeURIComponent(location.hash.slice(5)) : null);

function drawPanel() {
  const vin = openVin();
  const car = view.cars.find((one) => one.vin === vin);
  $('panel').hidden = !vin;
  $('split').classList.toggle('open', Boolean(vin));
  document.body.classList.toggle('car-open', Boolean(vin));
  if (car) document.title = `${view.demo ? 'Demo: ' : ''}${car.name} · Car search`;
  if (!vin) return;
  const head = (text) => [
    el('button', { class: 'btn back', type: 'button', 'data-key': 'back', onclick: closePanel }, 'Back to cars'),
    el('div', { class: 'head' }, el('h2', { id: 'panel-title', class: 'words', tabindex: '-1' }, text),
      el('button', { class: 'btn quiet close', type: 'button', 'data-key': 'close', onclick: closePanel }, 'Close'))];
  if (!car) {
    $('panel').replaceChildren(...head('Car not found'), el('p', { class: 'verdict' }, 'No saved car has this VIN.'));
    return;
  }
  const section = (title, ...children) => [el('h3', {}, title), ...children];
  $('panel').replaceChildren(...[
    ...head(car.name),
    el('p', { class: 'mut words' }, [car.trim, car.mileage && car.mileage.toLocaleString('en-US') + ' miles', 'VIN ' + car.vin].filter(Boolean).join(' · ')),
    car.summary && el('p', { class: 'verdict words' }, car.summary),
    saidIn('panel'),
    ...car.conflicts.map((conflict) => drawConflict(car, conflict)),
    drawDecision(car),
    drawScore(car, true),
    drawCategories(car),
    car.confidence && el('p', { class: 'mut' }, `Confidence ${car.confidence.grade}` + (car.confidence.means ? `: ${car.confidence.means}.` : '')),
    ...section('Must-haves', drawChecks(car, true)),
    drawStandingChecks(car),
    ...section('Price', drawPrices(car)),
    ...section('Ask the dealer', car.questions.length ? el('ol', {}, car.questions.map((text) => el('li', { class: 'words' }, text)))
      : missing('No questions saved yet.')),
    ...section('Price evidence', car.price_evidence.length ? el('ul', { class: 'rows' }, car.price_evidence.map(drawPriceEvidence))
      : missing('None saved. No discount is assumed.')),
    ...section('Listing age', drawListingAge(car)),
    ...section('Notes', drawNotes(car)),
    ...section('Sources', car.sources.length ? el('ul', { class: 'rows' }, car.sources.map(drawSource)) : missing('No source linked.')),
    ...section('History of your decisions', car.decisions.length ? el('ul', { class: 'rows' }, car.decisions.map(drawPastDecision))
      : missing('None yet.')),
    drawLinks(car),
  ].filter(Boolean));
}

const missing = (text) => el('p', { class: 'mut' }, text);

function sourceLinks(car, ids) {
  const found = car.sources.filter((source) => ids.includes(source.id));
  if (!found.length) return el('span', { class: 'warn' }, 'No source linked');
  return found.map((source, index) => [index ? ', ' : '', sourceLink(source, source.name)]);
}

function sourceLink(source, text) {
  if (source.file) return outside('/api/report?evidence=' + encodeURIComponent(source.id), text);
  return source.url ? outside(source.url, text) : el('span', {}, text);
}

function drawConflict(car, conflict) {
  return el('div', { class: 'decide' }, el('h3', {}, `${conflict.label}: sources disagree`),
    el('ul', {}, conflict.options.map((option) => el('li', { class: 'words' },
      option.url ? outside(option.url, option.source) : option.source || 'Unnamed source', ` says ${option.text}`))),
    conflict.waiting && el('p', { class: 'mut' }, 'You asked for more evidence. Nothing new has been saved yet.'),
    conflictButtons(car, conflict, 'panel'));
}

function drawDecision(car) {
  const words = { approve: 'You approved this', hold: 'You put this on hold', reject: 'You rejected this car', more_evidence: 'You asked for more evidence' };
  const answer = car.answer;
  return el('div', { class: 'decide' }, el('h3', {}, car.step.question),
    answer && el('p', {}, `${words[answer.decision]} on ${exact(answer.at)}. You can change your answer.`),
    car.blocks.length > 0 && el('div', {}, el('p', { class: 'mut' }, 'It cannot be approved yet:'),
      el('ul', {}, car.blocks.map((text) => el('li', { class: 'words' }, text)))),
    el('label', {}, 'Reason (optional, saved with your decision)', el('input', {
      type: 'text', maxlength: '2000', value: drafts['reason:' + car.vin] || '', 'data-key': 'reason:' + car.vin,
      oninput: (event) => { drafts['reason:' + car.vin] = event.target.value; },
    })), decisionButtons(car, 'panel'));
}

function drawCategories(car) {
  return el('table', { class: 'cats' }, el('tbody', {}, car.categories.map((category) => {
    const checked = category.points !== null && category.points !== undefined;
    return el('tr', {}, el('th', { scope: 'row' }, category.label),
      el('td', { class: 'points' + (checked ? '' : ' warn') }, checked ? `${category.points} of ${category.max}` : 'Not checked'),
      el('td', { class: 'why words' }, category.reason && category.reason + '. ', checked && sourceLinks(car, category.evidence)));
  })));
}

function drawChecks(car, own) {
  const checks = car.must_haves.filter((check) => check.own === own);
  if (!checks.length) return missing(view.must_haves_set_up ? 'You have none.' : 'Not set up yet. Ask your agent to add them to service/config.json.');
  const words = { pass: '', unknown: ' not confirmed', disputed: ': sources disagree' };
  return el('ul', { class: 'checks' }, checks.map((check) => el('li', {},
    mark(check.result, check.result === 'fail' ? check.bad : check.label + words[check.result]),
    check.result === 'pass' || check.result === 'fail' ? el('span', { class: 'mut' }, ' · ', sourceLinks(car, check.evidence)) : '')));
}

function drawStandingChecks(car) {
  const checks = car.must_haves.filter((check) => !check.own);
  const passed = checks.filter((check) => check.result === 'pass').length;
  return el('details', { class: 'more', open: checks.some((check) => check.result === 'fail' || check.result === 'disputed') },
    el('summary', { class: 'mut', 'data-key': 'standing' }, `Checked on every car: ${passed} of ${checks.length} confirmed`), drawChecks(car, false));
}

function drawPrices(car) {
  const { asking, estimated, written, changes } = car.prices;
  const cell = (label, price, none, ...rest) => el('div', {}, el('dt', {}, label),
    el('dd', { class: 'value' + (price.value ? '' : ' mut') }, price.value ? money(price.value) : none),
    price.value && [...rest, price.at ? exact(price.at) : 'time not recorded'].filter(Boolean).map((text) => el('dd', { class: 'mut words' }, text)));
  return el('div', {}, el('dl', { class: 'prices' },
    cell('Asking', asking, 'No price listed'),
    cell('Estimated with fees', estimated, 'Not yet', estimated.basis),
    cell('Written by dealer', written, 'Not yet')),
  changes.map((change) => el('p', { class: 'mut' },
    `${change.current < change.previous ? 'Cut' : 'Raised'} from ${money(change.previous)} to ${money(change.current)}, found ${exact(change.at)}`)),
  asking.value && el('p', { class: 'mut' }, 'Asking price source: ', sourceLinks(car, car.prices.evidence)));
}

function drawPriceEvidence(item) {
  return el('li', { class: 'words' }, item.summary, ' ', el('span', { class: 'tag' }, item.strength || 'Strength not rated'), ' ',
    item.url ? outside(item.url, 'Source') : el('span', { class: 'warn' }, 'No source linked'),
    item.limitations && el('p', { class: 'mut' }, item.limitations));
}

function drawListingAge(car) {
  const age = car.listing_age;
  if (!age) return missing('Not known. No listing date is saved.');
  return el('p', {}, `${age.at_least ? 'At least ' : ''}${count(age.days, 'day', 'days')} (${age.band}). `,
    el('span', { class: 'mut' }, `From ${age.source}, ${day(age.since)}.`));
}

function drawNotes(car) {
  const key = 'note:' + car.vin;
  const field = el('textarea', { rows: '2', maxlength: '5000', 'aria-label': 'New note', 'data-key': key,
    oninput: (event) => { drafts[key] = event.target.value; } }, drafts[key] || '');
  const add = () => {
    if (!field.value.trim()) { field.focus(); return; }
    attempt(async () => {
      await ask('/api/note', { entity_id: car.vin, note: field.value, origin: 'dashboard' });
      delete drafts[key];
      said = null;
      await load();
    });
  };
  return el('div', { class: 'rows' }, car.notes.length > 0 && el('ul', { class: 'rows' }, car.notes.map((note) => el('li', { class: 'words' },
    note.note, el('p', { class: 'mut' }, exact(note.timestamp))))),
  el('form', { class: 'rows', onsubmit: (event) => { event.preventDefault(); add(); } }, field,
    el('div', {}, el('button', { class: 'btn', type: 'submit', 'data-key': 'save-note' }, 'Save note'))));
}

function drawSource(source) {
  return el('li', { class: 'words' }, sourceLink(source, source.name), ' ', el('span', { class: 'tag' }, source.label),
    source.file && source.url && [' ', outside(source.url, 'Original page')],
    source.claim && el('p', {}, source.claim),
    el('p', { class: 'mut' }, source.checked_at ? `Checked ${exact(source.checked_at)} (${source.checked_ago})` : 'Time checked not recorded'));
}

function drawPastDecision(row) {
  return el('li', { class: 'words' }, row.text, row.detail && el('p', { class: 'mut' }, row.detail), row.note && el('p', {}, `“${row.note}”`),
    el('p', { class: 'mut' }, `${exact(row.at)} · ${row.origin ? 'from ' + row.origin : 'origin not recorded'}`));
}

function drawLinks(car) {
  const dealer = car.dealer;
  return el('div', { class: 'links' },
    car.listing_url ? outside(car.listing_url, 'Listing') : el('span', { class: 'mut' }, 'No listing link'),
    car.history_url ? outside(car.history_url, 'History report') : el('span', { class: 'mut' }, 'No history report link'),
    dealer.phone && (dealer.phone_url ? el('a', { href: dealer.phone_url }, dealer.phone) : el('span', {}, dealer.phone)),
    dealer.phone && dealer.phone_source && outside(dealer.phone_source, 'Where this number is from'),
    el('p', { class: 'mut words' }, dealer.name ? dealer.name + (dealer.minutes ? `, ${dealer.minutes} min away` : '') : 'Dealer not recorded'));
}

function closePanel() {
  const vin = openVin();
  history.pushState(null, '', location.pathname + location.search);
  said = null;
  draw();
  const row = document.querySelector(`[data-key="${CSS.escape('list:open:' + vin)}"]`);
  if (row) row.focus();
}

function routed() {
  if (!view) return;
  if (said && said.place === 'panel') said = null;
  const moved = tabNow() !== drawn;
  draw();
  if (moved) scrollTo(0, 0);
  if (!openVin()) return;
  $('panel').scrollTop = 0;
  if (matchMedia('(max-width: 820px)').matches) scrollTo(0, 0);
  $('panel-title').focus();
}

addEventListener('hashchange', routed);
addEventListener('popstate', () => { if (!openVin()) routed(); });
addEventListener('resize', () => document.documentElement.style.setProperty('--banner', $('demo').offsetHeight + 'px'));
addEventListener('keydown', (event) => { if (event.key === 'Escape' && openVin()) closePanel(); });
$('reload').addEventListener('click', reload);
attempt(load);
