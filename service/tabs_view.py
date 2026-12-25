"""Works out what the Compare, Dealers and Changes tabs and the call sheets show, from the same saved records as Cars.

As in car_view, everything is computed on each read. Every Changes row comes from one entry in the service's log.
"""
from datetime import timedelta

from car_view import (CATEGORY_LABELS, DEALER_HOURS, ROUTINE_FIELDS, STAGE_STEP, STEP_TEXT, STEPS, ago, amount, car_name,
                      decision_word, field_label, hours_since, humanize, inside, is_gone, moment, money, phone_link, plain,
                      readable, requirement_specs, says, source_links, supporting, web_link)

NOT_CHECKED, NOT_QUOTED, NO_PRICE = 'Not checked', 'Not quoted yet', 'No price listed'
NOT_ON_RECORD, NOT_RECORDED = 'Not on record', 'Not recorded'
# Evidence that no import named as a source still explains a change to a fact it supports when both were saved together.
# An agent may send the two a few minutes apart, and an older report cannot be where a newer value came from.
SAVED_TOGETHER = timedelta(hours=1)
CLIP = 220
INTERNAL_FIELDS = {'review_status', 'demo', 'conflicts', 'fact_sources'}
# The agent writes these itself from everything it read, so no single source stands behind them.
OWN_WORDS = {'summary', 'key_concern', 'confidence', 'history_verdict', 'questions', 'negotiation_evidence', 'score_reasons'}
PRICES = (('asking_price', NO_PRICE, 'Price'), ('estimated_otd', NOT_CHECKED, 'Estimate with fees'),
          ('written_otd', NOT_QUOTED, 'Written price with fees'))
FIELD_WORDS = {'key_concern': 'Main concern', 'questions': 'Questions to ask', 'negotiation_evidence': 'Price evidence',
               'score_reasons': 'Reasons for the score', 'carfax_url': 'History report link', 'listing_url': 'Listing link',
               'dealer_id': 'Dealer', 'stage': 'Stage', 'status': 'Listing status', 'official_site_url': 'Dealer site',
               'used_inventory_url': 'Dealer inventory page', 'estimated_otd_basis': 'What the estimate assumes'}
# The other name an evidence record may use for a field, since scores and facts share its `supports` list.
ALSO = {'asking_price': 'price', 'owners': 'ownership', 'title_status': 'title', 'title': 'title_status'}
# What each stage says is finished. The Cars groups are no use here: a car can finish a stage and still be set aside.
STAGE_WORDS = {'discovery': 'Found', 'verified': 'History check done', 'contact-ready': 'Documents in',
               'inspected': 'Inspection done', 'rejected': 'Rejected'}
ANSWERS = {'approve': ('You approved {}', 'Approved'), 'hold': ('You put {} on hold', 'On hold'),
           'reject': ('You rejected {}', 'Rejected'),
           'more_evidence': ('You asked for more evidence', 'More evidence asked for')}
TABLE_NAMES = {'vehicles': 'Cars', 'dealers': 'Dealers', 'evidence': 'Evidence', 'observations': 'Listing observations',
               'decisions': 'Decisions', 'changes': 'Changes', 'research_requests': 'Research requests', 'notes': 'Notes'}


def build(view, state, config, now):
    """Add what the other tabs draw to the Cars view, whose cars are already worked out."""
    stages = {group['key']: group['title'] for group in view['groups']}
    cars = [dict(car, facts=facts(car, stages[car['group']], view['must_haves_set_up']), open_facts=open_facts(car))
            for car in view['cars']]
    return dict(view, cars=cars, dealer_rows=dealer_rows(cars, readable(state)['dealers'], now),
                log=log_rows(state, config, now),
                tables=[dict(key=key, label=label, count=len(state[key])) for key, label in TABLE_NAMES.items()])


# ---- Compare and the call sheets ----

def fact(key, label, text, missing=NOT_CHECKED, **more):
    """One row of Compare. A fact nobody has is worded, so a gap can never look like a zero or a No."""
    return dict(key=key, label=label, text=text or missing, missing=not text, **more)


def priced(key, label, price, missing, note=None):
    if price['value'] is None:
        return fact(key, label, None, missing)
    return fact(key, label, money(price['value']), at=price['at'], note='. '.join(
        text for text in (note, None if price['at'] else 'Time not recorded') if text) or None)


def scored(car, key):
    """What the research found in one scoring category, or nothing when this search does not score it."""
    for category in car['categories']:
        if category['key'] == key:
            reason = str(category['reason']) if category['reason'] else None
            if category['points'] is None:
                return [fact(key, category['label'], None, note=reason)]
            return [fact(key, category['label'], reason or f"{category['points']} of {category['max']}, no reason saved")]
    return []


def facts(car, stage, must_haves_set_up):
    prices, score, age, seen, dealer = car['prices'], car['score'], car['listing_age'], car['seen'], car['dealer']
    asking, last = prices['asking'], (prices['changes'] or [None])[-1]
    was = f"Was {money(last['previous'])}" if last and last['current'] == asking['value'] else None
    line = car['must_have_line'] or (dict(tone=None, text='You have none') if must_haves_set_up else None)
    days = age and f"{'At least ' if age['at_least'] else ''}{age['days']} day{'' if age['days'] == 1 else 's'}"
    return [
        priced('asking', 'Asking price', asking, NO_PRICE, was),
        priced('estimated', 'Estimated with fees', prices['estimated'], NOT_CHECKED, prices['estimated']['basis']),
        priced('written', 'Written price with fees', prices['written'], NOT_QUOTED),
        fact('score', 'Score', f"{score['earned']} of {score['checkable']}" if score and score['checkable'] else None,
             note=car['score_problem']),
        fact('must_haves', 'Must-haves', line and line['text'], tone=line and line['tone'],
             note=None if line else 'Your must-haves are not set up'),
        fact('powertrain', 'Powertrain', car['powertrain']),
        fact('mileage', 'Mileage', car['mileage'] and f"{car['mileage']:,.0f}"),
        fact('owners', 'Owners', car['owners'] and f"{car['owners']:,.0f}"),
        *scored(car, 'service'), *scored(car, 'history'), *scored(car, 'condition'),
        fact('concern', 'Main concern', car['key_concern']),
        fact('listed', 'Listed for', days),
        fact('seen', 'Last seen listed', seen['at'] and seen['ago'], at=seen['at'],
             note='Listing gone. Not proof it sold' if car['gone'] else 'Recheck due' if seen['due'] else None),
        fact('drive', 'Drive', dealer['minutes'] and f"{dealer['minutes']:.0f} min",
             note=', '.join(filter(None, [dealer['name'], dealer['miles'] and f"{dealer['miles']:.0f} miles"])) or None),
        fact('stage', 'Stage', stage, note=None if car['group'] == 'aside' else 'Next: ' + inside(car['step']['label'])),
    ]


def open_facts(car):
    """Everything about this car that is still disputed or unknown, for the person to ask about or look at."""
    found = [f"{conflict['label']}: " + ', '.join(f"{option['source'] or 'an unnamed source'} says {option['text']}"
                                                  for option in conflict['options']) for conflict in car['conflicts']]
    unknown = [check['label'] for check in car['must_haves'] if check['result'] == 'unknown']
    unknown += [label for label, value in (('Mileage', car['mileage']), ('Number of owners', car['owners'])) if value is None]
    # The mileage and ownership categories would only repeat the two facts above.
    covered = {key for key, value in (('mileage', car['mileage']), ('ownership', car['owners'])) if value is None}
    if car['prices']['asking']['value'] is None:
        covered.add('price')
        found.append(f'Price: {inside(NO_PRICE)}')
    # "Price: not checked" beside a printed asking price would read as a mistake.
    unknown += ['Price against similar cars' if category['key'] == 'price' else category['label'] for category in car['categories']
                if category['points'] is None and category['key'] not in covered]
    return found + [f'{label}: {inside(NOT_CHECKED)}' for label in unknown]


# ---- Dealers ----

def dealer_rows(cars, dealers, now):
    """Every dealer on the list: those with cars first by drive time, then no match, then those never checked."""
    rows = []
    for dealer in dealers:
        here = [car for car in cars if car['dealer']['id'] == dealer.get('id')]
        hours = hours_since(dealer.get('inventory_last_checked_at'), now)
        checked = hours is not None
        rows.append(dict(
            id=dealer.get('id'), name=dealer.get('name') or dealer.get('id'), type=dealer.get('dealer_type'),
            minutes=amount(dealer.get('drive_time_minutes')), miles=amount(dealer.get('distance_miles')),
            # A dealer nobody has checked may have a matching car, so its count is unknown rather than zero.
            matches=len(here) if here or checked else None, aside=sum(car['group'] == 'aside' for car in here),
            checked=checked, checked_at=moment(dealer['inventory_last_checked_at']).isoformat() if checked else None,
            checked_ago=ago(hours) if checked else None, due=checked and hours > DEALER_HOURS,
            phone=dealer.get('phone'), phone_url=phone_link(dealer.get('phone')),
            phone_source=web_link(dealer.get('phone_source_url')), site=web_link(dealer.get('official_site_url')),
            inventory=web_link(dealer.get('used_inventory_url'))))
    return sorted(rows, key=lambda row: (not row['checked'], not row['matches'],
                                         row['minutes'] is None, row['minutes'] or 0, str(row['name'])))


# ---- Changes ----

def clock(value):
    """A saved time in words, in this computer's zone. A bare date stays a date."""
    stamp = moment(value)
    if stamp is None:
        return None
    text = f'{stamp:%b} {stamp.day}, {stamp.year}'
    if len(str(value).strip()) <= 10:
        return text
    return f"{text}, {stamp.hour % 12 or 12}:{stamp.minute:02d} {'AM' if stamp.hour < 12 else 'PM'} {stamp:%Z}"


def words(value, field=''):
    """Any saved value as text for the log, or None when there is nothing in it."""
    if value is None or value == '' or value == [] or value == {}:
        return None
    if isinstance(value, (list, dict)):
        return f'{len(value)} saved'
    text = (clock(value) if field.endswith(('_at', '_date')) else None) or plain(value)
    return text if len(text) <= CLIP else text[:CLIP].rstrip() + '…'


def sides(change):
    return change.get('previous'), change.get('current')


def log_row(what, before, after, note=None, sources=(), routine=False):
    return dict(what=what, before=before or NOT_RECORDED, after=after or NOT_RECORDED, note=note or None,
                sources=[source for source in sources if source], routine=routine)


def named(source):
    """A source as an import gave it: a name and perhaps an address."""
    if not isinstance(source, dict) or not source.get('name'):
        return None
    return dict(name=str(source['name']), url=web_link(source.get('url')))


class Records:
    """The saved records the log rows refer to, looked up once for the whole log."""

    def __init__(self, state, config, now):
        self.config, self.now = config, now
        self.specs = {spec['field']: spec for spec in requirement_specs(config.get('must_haves'))}
        self.specs['title'] = self.specs['title_status']
        self.cars = {car['vin']: car_name(car) for car in state['vehicles']}
        self.dealers = {row['id']: row.get('name') for row in state['dealers']}
        self.evidence = {row['id']: row for row in state['evidence']}
        self.answers = {}
        self.saved = {}
        for entry in state['changes']:
            row = self.evidence.get(entry.get('entity_id'))
            if row and (entry.get('detail') or {}).get('table') == 'evidence':
                self.saved.setdefault(row.get('vin'), []).append((moment(entry.get('timestamp')), row))

    def label(self, field):
        return FIELD_WORDS.get(field) or CATEGORY_LABELS.get(field) or field_label(field, self.config.get('must_haves'))

    def links(self, rows):
        return source_links(rows, self.now)

    def linked(self, vin, at, fields):
        """Evidence that supports any of these fields and was saved together with the change."""
        stamp, names = moment(at), {name for field in fields for name in (field, ALSO.get(field)) if name}
        rows = {row['id']: row for saved_at, row in self.saved.get(vin, [])
                if stamp and saved_at and abs(saved_at - stamp) <= SAVED_TOGETHER and supporting([row], *names)}
        return self.links(rows.values())

    def finding(self, field, value):
        """A check's answer in the words the rest of the screen uses, so "No structural damage" never reads as a No."""
        spec = self.specs[field]
        if value is None:
            return NOT_CHECKED
        if says(value, spec['pass_']):
            return spec['label']
        return spec['bad'] if spec['bad'] and says(value, spec['fail']) else f"{spec['label']}: {words(value)}"


def log_rows(state, config, now):
    """The whole log as rows, newest first. One entry can hold several changes and always gives at least one row."""
    records, entries = Records(readable(state), config, now), []
    for entry in state['changes']:
        entity, detail = entry.get('entity_id'), entry.get('detail') or {}
        who, vin = records.cars.get(entity) or records.dealers.get(entity) or str(entity), entity if entity in records.cars else None
        kind, table = entry.get('kind'), detail.get('table')
        if kind in ('added', 'updated') and table == 'vehicles':
            rows = car_entry(entry, records)
        elif kind in ('added', 'updated') and table == 'dealers':
            rows = dealer_entry(entry, records)
        elif kind in ('added', 'updated') and table in ('evidence', 'observations'):
            rows = [evidence_entry(entry, records) if table == 'evidence' else observation_entry(entry, records)]
            vin = (records.evidence.get(entity) or {}).get('vin') if table == 'evidence' else \
                ((detail.get('differences') or {}).get('vin') or {}).get('current')
            who, vin = records.cars.get(vin) or (f'VIN {vin}' if vin else 'No car linked'), vin if vin in records.cars else None
        else:
            rows = [other_entry(entry, records, bool(vin))]
            who = 'Whole search' if kind == 'research_requested' else who
        entries.append([dict(row, at=entry.get('timestamp'), ago=ago(hours_since(entry.get('timestamp'), now)), name=who, vin=vin)
                        for row in rows])
    # Rows that share a time keep the order they were saved in, so an import's cars come before the evidence behind them.
    return sorted((row for rows in entries for row in rows), key=lambda row: str(row['at']), reverse=True)


def described(changes, records):
    """Before and after for a group of fields that share one row, leaving out those with nothing on either side."""
    changes = {field: change for field, change in changes.items() if any(words(value) for value in sides(change))} or changes
    def side(index):
        return '; '.join(f'{records.label(field)}: {words(sides(change)[index], field) or inside(NOT_RECORDED)}'
                         for field, change in sorted(changes.items()))
    if len(changes) == 1:
        (field, change), = changes.items()
        return words(sides(change)[0], field), words(sides(change)[1], field)
    return side(0) if any(words(sides(change)[0]) for change in changes.values()) else None, side(1)


def titled(changes, records, several):
    """What to call a row: its one field by name, or a word for the group."""
    if len(changes) > 1:
        return several
    (field, change), = changes.items()
    known, still = words(sides(change)[0]), words(sides(change)[1])
    return f"{records.label(field)} {'changed' if known and still else 'added' if still else 'removed'}"


def car_entry(entry, records):
    vin, detail = entry['entity_id'], entry['detail']
    changes = dict(detail.get('differences') or {})
    given = named(detail.get('source'))

    def sources(*fields):
        found = records.linked(vin, entry.get('timestamp'), fields)
        if given is None:
            return found
        # The same source saved as evidence can be opened, which a bare name cannot.
        return [given] if given['url'] else [link for link in found if link['name'] == given['name']] or [given]

    if entry['kind'] == 'added':
        price, miles = (amount((changes.get(field) or {}).get('current')) for field in ('asking_price', 'mileage'))
        page = web_link((changes.get('listing_url') or {}).get('current'))
        return [log_row('New car', NOT_ON_RECORD, f"{money(price) if price else NO_PRICE}, "
                        + (f'{miles:,.0f} miles' if miles else 'mileage not checked'),
                        sources=sources('asking_price', 'mileage') or [page and dict(name='Listing', url=page)])]

    rows = []
    for field, missing, label in PRICES:
        before, after = (amount(value) for value in sides(changes.get(field) or {}))
        if not before and not after:
            continue
        del changes[field]
        basis = changes.pop('estimated_otd_basis', None) if field == 'estimated_otd' else None
        move = 'added' if not before else 'removed' if not after else 'cut' if after < before else 'rise'
        rows.append(log_row(f'{label} {move}', money(before) if before else missing, money(after) if after else missing,
                            note=basis and words(basis.get('current')),
                            sources=sources(field) or [basis and dict(name='An estimate, not a quote', url=None)]))
    known, found = (value or [] for value in sides(changes.get('conflicts') or {}))
    rows += [disagreement(conflict, records) for conflict in found if conflict not in known]
    if 'status' in changes:
        before, after = sides(changes.pop('status'))
        gone, was_gone = is_gone(dict(status=after)), is_gone(dict(status=before))
        what = 'Listing gone' if gone and not was_gone else 'Listing back' if was_gone and not gone else 'Listing status changed'
        rows.append(log_row(what, words(before) and humanize(words(before)), 'Status unconfirmed' if gone else words(after) and humanize(words(after)),
                            note='Not proof it sold' if gone else None, sources=sources('status', 'listing')))
    if 'stage' in changes:
        before, after = sides(changes.pop('stage'))
        reason = changes.pop('rejected_reason', None)
        rejected, step = after == 'rejected', STEP_TEXT[STAGE_STEP.get(after, STEPS[0])]
        was, becomes = (value and STAGE_WORDS.get(value, humanize(value)) for value in (words(before), words(after)))
        rows.append(log_row('Car rejected' if rejected else 'Stage changed', was, becomes,
                            note=(reason and words(reason.get('current'))) if rejected else 'Next: ' + inside(step['label']),
                            sources=sources('stage') or [dict(name='Research notes', url=None)]))
    if 'scores' in changes:
        rows.append(score_change(*sides(changes.pop('scores')), records, lambda *keys: records.linked(vin, entry.get('timestamp'), keys) or sources()))
    checks = {field: changes.pop(field) for field in list(changes) if field in records.specs}
    if checks:
        before, after = (', '.join(dict.fromkeys(records.finding(field, sides(checks[field])[index]) for field in sorted(checks)))
                         for index in (0, 1))
        rows.append(log_row('Checks recorded', before, after, sources=sources(*checks)))
    if amount(sides(changes.get('mileage') or {})[1]):
        before, after = (amount(value) for value in sides(changes.pop('mileage')))
        rows.append(log_row('Mileage changed' if before else 'Mileage added', f'{before:,.0f} miles' if before else NOT_CHECKED,
                            f'{after:,.0f} miles', sources=sources('mileage')))
    routine = {field: changes.pop(field) for field in list(changes) if field in ROUTINE_FIELDS}
    own = {field: changes.pop(field) for field in list(changes) if field in OWN_WORDS}
    rest = {field: change for field, change in changes.items() if field not in INTERNAL_FIELDS}
    if rest:
        pages = [dict(name=records.label(field), url=web_link(change.get('current'))) for field, change in rest.items()]
        rows.append(log_row(titled(rest, records, 'Details recorded'), *described(rest, records),
                            sources=sources(*rest) or (pages if all(page['url'] for page in pages) else [])))
    if own:
        rows.append(log_row(titled(own, records, 'Research notes updated'), *described(own, records),
                            sources=[dict(name='Research notes', url=None)]))
    if not rows and 'fact_sources' in changes:
        before, after = (value or {} for value in sides(changes['fact_sources']))
        linked = [field for field in after if after[field] != before.get(field)]
        rows.append(log_row('Source linked', None, ', '.join(records.label(field) for field in linked),
                            sources=[named(after[field]) for field in linked[:1]]))
    if 'last_confirmed_active_at' in routine:
        before, after = sides(routine['last_confirmed_active_at'])
        rows.append(log_row('Seen listed', clock(before), clock(after), sources=sources('asking_price', 'status', 'listing'), routine=True))
    elif routine or not rows:
        rows.append(log_row('Price rechecked' if routine else 'Record updated', *described(routine or changes, records) if routine or changes
                            else (None, None), sources=sources('asking_price'), routine=bool(routine)))
    return rows


def disagreement(conflict, records):
    def told(side):
        value, source = conflict.get(side), named(conflict.get(side + '_source'))
        spec = records.specs.get(conflict['field'])
        text = records.finding(conflict['field'], value) if spec and isinstance(value, bool) else words(value) or NOT_RECORDED
        return f"{text}, {source['name'] if source else 'unnamed source'}"
    return log_row('Sources disagree', told('previous'), told('incoming'), note=records.label(conflict['field']),
                   sources=[named(conflict.get('incoming_source'))])


def score_change(before, after, records, sources):
    """One row for a whole scoring pass. A later pass also says which categories moved."""
    before, after = (value if isinstance(value, dict) else {} for value in (before, after))
    weights = records.config['weights']

    def total(scores):
        known = {key: points for key, points in scores.items() if points is not None and key in weights}
        return f'{sum(known.values())} of {sum(weights[key] for key in known)}' if known else 'Not scored yet'

    def points(scores, key):
        return inside(NOT_CHECKED) if scores.get(key) is None else f"{scores[key]} of {weights.get(key, 'unknown')}"
    moved = [key for key in [*weights, *sorted(set(after) - set(weights))] if before.get(key) != after.get(key)]
    if not before:
        return log_row('Scored', total(before), total(after), sources=sources(*moved))
    note = '; '.join(f'{records.label(key)} {points(after, key)}, was {points(before, key)}' for key in moved)
    return log_row('Score changed', total(before), total(after), note, sources(*moved))


def dealer_entry(entry, records):
    changes = dict(entry['detail'].get('differences') or {})
    pages = {field: web_link((changes.get(field) or {}).get('current')) for field in ('official_site_url', 'phone_source_url')}
    site = [dict(name=label, url=pages[field]) for field, label in (('official_site_url', 'Dealer site'), ('phone_source_url', 'Phone source'))
            if pages[field]]
    if entry['kind'] == 'added':
        kind = words((changes.get('dealer_type') or {}).get('current'))
        minutes = amount((changes.get('drive_time_minutes') or {}).get('current'))
        return [log_row('Dealer added', NOT_ON_RECORD, ', '.join(filter(None, [kind, minutes and f'{minutes:.0f} min away'])) or 'On the list',
                        sources=site[:1])]
    checked = changes.pop('inventory_last_checked_at', None)
    changes = {field: change for field, change in changes.items() if field not in INTERNAL_FIELDS}
    rows = [log_row(titled(changes, records, 'Dealer details updated'), *described(changes, records), sources=site)] if changes else []
    if checked or not rows:
        rows.append(log_row('Dealer checked' if checked else 'Dealer updated', *(clock(value) for value in sides(checked or {})),
                            routine=bool(checked)))
    return rows


def evidence_entry(entry, records):
    changes = dict(entry['detail'].get('differences') or {})
    row = records.evidence.get(entry['entity_id'])
    links = records.links([row]) if row else []
    if entry['kind'] == 'added':
        claim, label = (words((changes.get(field) or {}).get('current')) for field in ('claim', 'status'))
        return log_row('Evidence added', NOT_ON_RECORD, claim or 'Saved, with no claim written down', label or 'Not labeled', links)
    checked = changes.pop('retrieved_at', None)
    changes = {field: change for field, change in changes.items() if field not in INTERNAL_FIELDS}
    if changes:
        return log_row(titled(changes, records, 'Evidence updated'), *described(changes, records), sources=links)
    return log_row('Evidence rechecked', *(clock(value) for value in sides(checked or {})), sources=links, routine=True)


def observation_entry(entry, records):
    changes = {field: change for field, change in (entry['detail'].get('differences') or {}).items() if field not in INTERNAL_FIELDS}
    current = {field: change.get('current') for field, change in changes.items()}
    if entry['kind'] == 'updated' and changes:
        return log_row(titled(changes, records, 'Observation updated'), *described(changes, records), routine=True)
    price, miles, page = amount(current.get('asking_price')), amount(current.get('mileage')), web_link(current.get('listing_url'))
    seen = clock(current.get('observed_at'))
    found = 'Listing gone, status unconfirmed' if is_gone(dict(status=current.get('availability'))) else \
        f"{money(price) if price else NO_PRICE}, {f'{miles:,.0f} miles' if miles else 'mileage not checked'}"
    return log_row('Listing observed', NOT_ON_RECORD, found,
                   f'Seen {seen}' if seen else 'Time seen not recorded', [page and dict(name='Listing', url=page)], routine=True)


def other_entry(entry, records, is_car):
    """Decisions, notes, requests and any kind of entry this version does not know, which is shown as it was saved."""
    kind, detail = entry.get('kind'), entry.get('detail') or {}
    origin = detail.get('origin')
    yours = [dict(name='Your decision' + (f', from {origin}' if origin else ''), url=None)]
    note = words(detail.get('note'))
    if kind == 'conflict_settled':
        given = ', '.join(f"{words(option.get('value'))} ({(option.get('source') or {}).get('name') or 'unnamed source'})"
                          for option in detail.get('values') or [])
        return log_row('You settled a disagreement', given, words(detail.get('chosen')),
                       '. '.join(filter(None, [records.label(detail.get('field')), note])), yours)
    if kind == 'decision':
        gate, answer = str(detail.get('gate') or ''), ANSWERS.get(decision_word(detail.get('decision')))
        about = records.label(gate[len('conflict:'):]) if gate.startswith('conflict:') else \
            STEP_TEXT[gate]['label'] if gate in STEP_TEXT else humanize(gate)
        what, after = answer or ('You decided', words(detail.get('decision')))
        before = records.answers.get((entry['entity_id'], gate), 'No answer yet')
        records.answers[entry['entity_id'], gate] = after
        return log_row(what.format('a car' if is_car else 'a step'), before, after, '. '.join(filter(None, [about, note])), yours)
    if kind == 'note':
        return log_row('Note added', NOT_ON_RECORD, note, sources=[dict(name='Your note', url=None)])
    if kind == 'research_requested':
        return log_row('Research request saved', NOT_ON_RECORD, words(detail.get('scope')), 'It starts no agent by itself',
                       [dict(name='Saved request', url=None)])
    return log_row(humanize(kind or 'Unknown entry'), None, '; '.join(f'{humanize(key)}: {words(value, key) or inside(NOT_RECORDED)}'
                                                                     for key, value in sorted(detail.items())))
