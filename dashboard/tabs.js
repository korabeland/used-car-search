'use strict';
// The Compare, Dealers and Changes tabs, the call sheets and the downloads. app.js holds what every tab shares.

const MOST_CARS = 3;
const CALL_QUESTIONS = 3;
// More than any page has room for: the print style shows as many as fit.
const NOTE_LINES = 20;
const LOG_ROWS = 50;
let picks = null;
let logRows = LOG_ROWS;
let routineShown = false;

// Phones restyle these tables as blocks, and some browsers then drop the table for screen readers unless it has roles.
const table = (style, label, ...children) => el('table', { class: style, role: 'table', 'aria-label': label }, ...children);
const row = (...cells) => el('tr', { role: 'row' }, ...cells);
const columnHead = (...content) => el('th', { role: 'columnheader', scope: 'col', class: 'words' }, ...content);

/** A table of records. Each cell carries its column's name, which a phone shows beside the value. */
function records(style, label, columns, rows) {
  return table('records ' + style, label,
    el('thead', { role: 'rowgroup' }, row(columns.map((name) => columnHead(name)))),
    el('tbody', { role: 'rowgroup' }, rows.map((cells) => row(cells.map((content, index) => el('td', {
      role: 'cell', class: 'words', 'data-label': columns[index],
    }, el('div', {}, content)))))));
}

// ---- Compare ----

/** The person's cars, or before they choose, the first three that are not set aside. */
function compared() {
  const found = (vins) => vins.map((vin) => view.cars.find((car) => car.vin === vin)).filter(Boolean);
  return picks ? found(picks).slice(0, MOST_CARS)
    : found(view.groups.filter((group) => group.key !== 'aside').flatMap((group) => group.cars)).slice(0, MOST_CARS);
}

function drawCompare() {
  const cars = compared();
  const heading = el('div', { class: 'head' }, el('h2', {}, 'Compare up to three'),
    cars.length > 0 && el('button', { class: 'btn', type: 'button', 'data-key': 'print', onclick: () => print() }, 'Print call sheets'));
  $('tab-compare').replaceChildren(heading, ...view.cars.length ? [drawChooser(cars), cars.length ? drawComparison(cars)
    : el('p', { class: 'none' }, 'No car is picked. Open "Choose cars" and tick up to three.')]
    : [el('p', { class: 'none' }, 'No cars yet. ' + view.empty)]);
  $('sheets').replaceChildren(...cars.map(drawSheet));
}

function drawChooser(cars) {
  const picked = cars.map((car) => car.vin);
  const full = picked.length >= MOST_CARS;
  const pick = (vin) => (event) => {
    picks = event.target.checked ? [...picked, vin] : picked.filter((one) => one !== vin);
    saveFilters();
    draw();
  };
  const box = (car) => el('label', { class: 'pick' }, el('input', {
    type: 'checkbox', checked: picked.includes(car.vin), disabled: full && !picked.includes(car.vin),
    'data-key': 'pick:' + car.vin, onchange: pick(car.vin),
  }), el('span', { class: 'words' }, car.name, el('span', { class: 'mut' }, ' ' + [car.trim,
    car.mileage && car.mileage.toLocaleString('en-US') + ' miles',
    car.prices.asking.value ? money(car.prices.asking.value) : 'no price listed'].filter(Boolean).join(' · '))));
  return el('details', { class: 'chooser' }, el('summary', { 'data-key': 'chooser' }, 'Choose cars'),
    el('p', { class: 'mut' }, full ? 'Three is the most. Untick one to pick another.' : `${picked.length} of ${MOST_CARS} picked.`),
    view.groups.filter((group) => group.cars.length).map((group) => el('fieldset', {}, el('legend', {}, group.title),
      group.cars.map((vin) => box(view.cars.find((car) => car.vin === vin))))));
}

function drawComparison(cars) {
  const result = table('compare', 'Comparison',
    el('thead', { role: 'rowgroup' }, row(el('td', { role: 'cell' }), cars.map((car) => columnHead(carLink(car, 'compare'),
      el('span', { class: 'mut' }, car.trim || 'Trim not recorded'))))),
    el('tbody', { role: 'rowgroup' }, cars[0].facts.map(({ key, label }) => row(
      el('th', { role: 'rowheader', scope: 'row' }, label),
      cars.map((car) => el('td', { role: 'cell', class: 'words' }, drawFact(car, car.facts.find((fact) => fact.key === key))))))));
  result.style.setProperty('--cars', cars.length);
  return result;
}

function drawFact(car, fact) {
  const about = [fact.note, fact.at && exact(fact.at)].filter(Boolean).map((text) => el('p', { class: 'mut' }, text));
  if (fact.key === 'score' && !fact.missing) return drawScore(car);
  // A dealer that lists no price is a finding. Every other gap is something nobody has checked yet.
  if (fact.missing) return [el('span', { class: fact.key === 'asking' ? '' : 'warn' }, fact.text), about];
  return [fact.tone ? mark(fact.tone, fact.text) : el('span', {}, fact.text), about];
}

// ---- Call sheets, seen only on paper ----

function drawSheet(car) {
  const { asking, estimated, written } = car.prices;
  const dealer = car.dealer;
  const part = (title, ...children) => el('section', {}, el('h3', {}, title), ...children);
  const lines = (many) => Array.from({ length: many }, () => el('div', { class: 'rule' }));
  const price = (key, value, how) => {
    const fact = car.facts.find((one) => one.key === key);
    return el('tr', {}, el('th', { scope: 'row' }, fact.label), el('td', {}, el('b', {}, fact.text)),
      el('td', {}, value.value ? [how, value.at ? exact(value.at) : 'time not recorded'].filter(Boolean).join('. ') : ''));
  };
  const unsaved = CALL_QUESTIONS - car.questions.length;
  return el('article', { class: 'sheet' },
    view.demo && el('p', { class: 'invented' }, 'Demo. This car, dealer, price and phone number are invented. Do not call.'),
    el('header', {}, el('h2', { class: 'words' }, 'Call sheet: ' + car.name), el('p', {}, 'Facts as of ' + exact(view.now))),
    el('p', { class: 'words' }, car.tags.length > 0 && el('b', {}, car.tags.map((tag) => tag.text).join(', ') + '. '),
      [car.trim, car.powertrain, car.mileage ? car.mileage.toLocaleString('en-US') + ' miles' : 'mileage not checked',
        car.owners ? count(car.owners, 'owner', 'owners') : 'owners not checked'].filter(Boolean).join(' · ')),
    el('div', { class: 'who' },
      el('div', {}, el('p', {}, dealer.name || 'Dealer not recorded'), el('p', { class: 'phone' }, dealer.phone || 'No phone number saved'),
        el('p', { class: 'words' }, dealer.phone_source ? 'Number from ' + dealer.phone_source : dealer.phone ? 'Where this number is from: not recorded' : '')),
      el('dl', {}, [
        ['VIN', car.vin], ['Stock number', car.stock_number || 'Not recorded'], ['Listing', car.listing_url || 'No listing link saved', 'words link'],
        ['Last seen listed', car.seen.at ? `${exact(car.seen.at)}. Ask first if it is still for sale.` : 'Not recorded. Ask first if it is for sale.'],
      ].map(([label, text, look = 'words']) => el('div', {}, el('dt', {}, label), el('dd', { class: look }, text))))),
    part('Prices, kept apart', el('table', {}, el('tbody', {},
      price('asking', asking, 'From the listing'), price('estimated', estimated, estimated.basis || 'What it assumes is not recorded'),
      price('written', written, 'In writing from the dealer'),
      el('tr', {}, el('th', { scope: 'row' }, 'Total with every fee, from this call'), el('td', { colspan: '2', class: 'fill' }))))),
    part('Three questions', el('ol', {}, car.questions.slice(0, CALL_QUESTIONS).map((text) => el('li', { class: 'words' }, text, lines(2))),
      Array.from({ length: Math.max(unsaved, 0) }, () => el('li', {}, 'No question saved here yet.', lines(2)))),
    unsaved < 0 && el('p', {}, `${count(-unsaved, 'more question is', 'more questions are')} saved in this car's details.`)),
    part('Still open', car.open_facts.length ? el('ul', { class: 'open' }, car.open_facts.map((text) => el('li', { class: 'words' }, text)))
      : el('p', {}, 'Nothing. Every fact has an answer.')),
    part('Price evidence', car.price_evidence.length
      ? el('ul', {}, car.price_evidence.map((item) => el('li', { class: 'words' }, `${item.summary} (${item.strength || 'strength not rated'})`)))
      : el('p', {}, 'None saved. No discount is assumed.')),
    el('section', { class: 'notes' }, el('h3', {}, 'Who you spoke with, when, and what they said'), lines(NOTE_LINES)));
}

// ---- Dealers ----

function drawDealers() {
  const rows = view.dealer_rows;
  const checked = rows.filter((dealer) => dealer.checked);
  const none = checked.filter((dealer) => !dealer.matches).length;
  const unlisted = view.cars.filter((car) => !rows.some((dealer) => dealer.id === car.dealer.id));
  const done = checked.length === rows.length ? count(rows.length, 'dealer', 'dealers') : `${checked.length} of ${count(rows.length, 'dealer', 'dealers')}`;
  $('tab-dealers').replaceChildren(...[
    el('h2', {}, rows.length ? `${done} checked, ${none} with no match` : 'No dealers yet'),
    rows.length ? el('p', { class: 'mut' }, view.dealers.due ? `Recheck due: ${count(view.dealers.due, 'dealer', 'dealers')}.` : 'No recheck is due.')
      : el('p', { class: 'none' }, 'Your agent adds every dealer it finds here, those with no matching car included.'),
    unlisted.length > 0 && el('p', { class: 'warn words' }, `${count(unlisted.length, 'car is', 'cars are')} not counted here, because the dealer is not on this list: `
      + unlisted.map((car) => car.name).join(', ') + '.'),
    rows.length > 0 && records('dealers', 'Dealers', ['Dealer', 'Type', 'Drive', 'Matches', 'Last checked', 'Phone'], rows.map(dealerCells)),
  ].filter(Boolean));
}

function dealerCells(dealer) {
  const gap = (text) => el('span', { class: 'warn' }, text);
  const pages = [dealer.site && outside(dealer.site, 'Site'), dealer.inventory && outside(dealer.inventory, 'Inventory')].filter(Boolean);
  const time = dealer.checked && el('p', { class: 'mut' }, exact(dealer.checked_at));
  return [
    [el('b', {}, dealer.name), pages.length > 0 && el('p', { class: 'mut' }, pages.flatMap((link, index) => (index ? [' · ', link] : [link])))],
    dealer.type || gap('Not checked'),
    [dealer.minutes ? Math.round(dealer.minutes) + ' min' : gap('Not checked'), dealer.miles && el('p', { class: 'mut' }, Math.round(dealer.miles) + ' miles')],
    [dealer.matches === null ? gap('Not checked') : String(dealer.matches), dealer.aside > 0 && el('p', { class: 'mut' }, dealer.aside + ' set aside')],
    [dealer.due ? el('span', { class: 'tag warn' }, 'Recheck: ' + dealer.checked_ago) : dealer.checked ? dealer.checked_ago : gap('Not checked'), time],
    [dealer.phone ? (dealer.phone_url ? el('a', { href: dealer.phone_url }, dealer.phone) : dealer.phone) : gap('Not recorded'),
      dealer.phone && dealer.phone_source && el('p', { class: 'mut' }, outside(dealer.phone_source, 'Number source'))],
  ];
}

// ---- Changes ----

function drawChanges() {
  const routine = view.log.filter((item) => item.routine).length;
  const rows = routineShown ? view.log : view.log.filter((item) => !item.routine);
  const shown = rows.slice(0, logRows);
  const older = rows.length - shown.length;
  $('tab-changes').replaceChildren(...[
    el('h2', {}, 'What changed, newest first'),
    !view.log.length && el('p', { class: 'none' }, 'Nothing has been saved yet, so there is no change to show.'),
    routine > 0 && el('p', { class: 'mut' }, `${count(routine, 'routine recheck', 'routine rechecks')} ${routineShown ? 'shown' : 'hidden'}. `,
      el('button', { class: 'linkish', type: 'button', 'data-key': 'routine', onclick: () => { routineShown = !routineShown; draw(); } },
        routineShown ? 'Hide them' : 'Show them')),
    shown.length > 0 && records('log', 'Changes', ['When', 'What', 'Car or dealer', 'Before', 'After', 'Source'], shown.map(logCells)),
    older > 0 && el('button', { class: 'btn more', type: 'button', 'data-key': 'older', onclick: () => { logRows += LOG_ROWS; draw(); } },
      `Show ${Math.min(older, LOG_ROWS)} older`),
  ].filter(Boolean));
}

function logCells(item) {
  return [
    [item.ago, item.at && el('p', { class: 'mut' }, exact(item.at))],
    [item.what, item.note && el('p', { class: 'mut' }, item.note)],
    item.vin ? carLink(item, 'log') : item.name,
    item.before, item.after,
    item.sources.length ? item.sources.map((source, index) => [index ? ', ' : '', sourceLink(source, source.name)])
      : el('span', { class: 'mut' }, 'Source not recorded'),
  ];
}

// ---- Downloads ----

function drawDownloads() {
  if (DEMO_FILE) {
    $('downloads').replaceChildren(el('h2', {}, 'Download a table as CSV'),
      el('p', { class: 'mut' }, 'CSV downloads work when you run this dashboard on your computer with ',
        el('code', {}, 'python3 service/server.py --demo'), '.'));
    return;
  }
  $('downloads').replaceChildren(el('h2', {}, 'Download a table as CSV'), el('ul', {}, view.tables.map((one) => el('li', {},
    el('a', { href: '/api/export?table=' + one.key, download: true, 'data-key': 'download:' + one.key }, one.label),
    el('span', { class: 'mut' }, ` ${one.count.toLocaleString('en-US')}`)))));
}
