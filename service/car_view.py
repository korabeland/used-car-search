"""Works out what the Cars screen shows from the saved records: ages, must-haves, stages and open questions.

Everything here is computed on each read and nothing is stored, so a screen can never disagree with the log.
"""
from contextvars import ContextVar
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

# Set to timezone.utc only when exporting the deterministic demo snapshot, so every machine matches.
VIEW_TZ = ContextVar('view_tz', default=None)

STEPS = ('deeper-checks', 'documents', 'visit', 'offer')
# The stage a car has completed decides which step the person is asked about next. An unrecorded or unrecognized
# stage counts as discovery, the earliest one, so a gap in the record can never overstate progress.
STAGE_STEP = {'discovery': 'deeper-checks', 'rejected': 'deeper-checks', 'verified': 'documents',
              'contact-ready': 'visit', 'inspected': 'offer'}
STEP_TEXT = {
    'deeper-checks': dict(label='Deeper checks', question='Approve deeper checks on this car?',
                          next='The next step is reading its full history and service records.'),
    'documents': dict(label='Finalist, ask for documents', question='Make this a finalist?',
                      next='The next step is asking the dealer for documents.'),
    'visit': dict(label='Visit and inspection', question='Visit this car and have it inspected?',
                  next='The next step is a visit and an independent inspection.'),
    'offer': dict(label='Offer', question='Make an offer on this car?',
                  next='The next step is an offer, which you make yourself.'),
}
DECISION_WORDS = {'approve': 'approve', 'approved': 'approve', 'hold': 'hold', 'on hold': 'hold', 'held': 'hold',
                  'reject': 'reject', 'rejected': 'reject', 'more evidence': 'more_evidence',
                  'need more evidence': 'more_evidence', 'settle': 'settle'}
CATEGORY_LABELS = {'history': 'Title and accidents', 'service': 'Service records', 'price': 'Price',
                   'mileage': 'Mileage and age', 'powertrain': 'Powertrain', 'ownership': 'Ownership',
                   'condition': 'Condition', 'fit': 'Fits your use', 'dealer': 'Dealer'}
CONFIDENCE = {'A': 'everything checked, including an inspection', 'B': 'full history checked, inspection still to come',
              'C': 'a direct listing, history not fully checked', 'D': 'too little evidence, or sources disagree'}
# The brief's "always on" requirements. `since` is the first step that needs each one confirmed: only the history
# check can answer most of them, and only the dealer can answer the last. A confirmed failure blocks every step.
STANDING = (
    dict(field='title_status', also='title', label='Clean title', bad='Title is not clean', since='documents', pass_=['clean'],
         fail=['salvage', 'rebuilt', 'branded', 'flood', 'junk', 'lemon']),
    dict(field='structural_damage', label='No structural damage', bad='Structural damage', since='documents', pass_=[False], fail=[True]),
    dict(field='flood', label='No flood damage', bad='Flood damage', since='documents', pass_=[False], fail=[True]),
    dict(field='odometer_conflict', label='Mileage adds up', bad='Mileage records conflict', since='documents', pass_=[False], fail=[True]),
    dict(field='theft_record', label='No theft record', bad='Theft record', since='documents', pass_=[False], fail=[True]),
    dict(field='vin_matches', label='VIN matches on every document', bad='A document shows another VIN',
         since='documents', pass_=[True], fail=[False]),
    dict(field='history_reviewed', label='Full history report read', bad='', since='documents', pass_=[True], fail=[]),
    dict(field='inspection_allowed', label='Independent inspection allowed', bad='Dealer refuses an inspection',
         since='visit', pass_=[True], fail=[False]),
)
PROMISING_HOURS, OTHER_HOURS, DEALER_HOURS = 24, 48, 72
# A recheck that only confirms a car is still listed must not bring back a question the person already answered.
ROUTINE_FIELDS = {'last_confirmed_active_at', 'asking_price_at', 'estimated_otd_at', 'written_otd_at'}
QUEUE_BATCH = 8
TEXT_FIELDS = {
    'vehicles': ('year', 'make', 'model', 'trim', 'powertrain', 'stage', 'status', 'summary', 'key_concern', 'confidence',
                 'dealer_id', 'dealer_name', 'rejected_reason', 'listing_first_seen_source', 'estimated_otd_basis', 'stock_number'),
    'dealers': ('name', 'phone', 'dealer_type'), 'evidence': ('source', 'claim', 'status'), 'observations': ('dealer_id',)}


def moment(value):
    """Read a saved time. A time with no zone is taken as this computer's local time."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        # Python before 3.11 cannot read a trailing Z.
        stamp = datetime.fromisoformat(re.sub(r'[Zz]$', '+00:00', value.strip()))
        tz = VIEW_TZ.get()
        return stamp.astimezone(tz) if tz is not None else stamp.astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def stamped(value):
    """The saved time with its zone, so the page never has to guess what a bare date meant."""
    stamp = moment(value)
    return stamp and stamp.isoformat()


def hours_since(value, now):
    stamp = moment(value)
    if stamp is None:
        return None
    hours = (now - stamp).total_seconds() / 3600
    # A time in the future is a mistake in the record, not a fresh check. Six minutes allows for clock drift.
    return None if hours < -0.1 else max(0.0, hours)


def ago(hours):
    if hours is None:
        return 'time not recorded'
    if hours < 1:
        return 'under an hour ago'
    count, unit = (round(hours), 'hour') if hours < 48 else (round(hours / 24), 'day')
    return f'{count} {unit}{"" if count == 1 else "s"} ago'


def amount(value):
    """A price or a count, or None. Zero is not a price, so it reads as not recorded."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 1e12:
        return None
    return value


def money(value):
    return f'${value:,.0f}'


def web_link(value):
    """Return the address only when it is an ordinary web page, so a listing cannot supply a script link."""
    if not isinstance(value, str) or any(ord(char) < 33 for char in value):
        return None
    try:
        parts = urlparse(value)
    except ValueError:
        return None
    return value if parts.scheme in ('http', 'https') and parts.netloc else None


def phone_link(value):
    if not isinstance(value, str) or not re.fullmatch(r'\+?[\d\s().-]{7,24}', value.strip()):
        return None
    digits = re.sub(r'\D', '', value)
    return 'tel:+' + (digits if value.strip().startswith('+') else '1' + digits if len(digits) == 10 else digits)


def decision_word(value):
    return DECISION_WORDS.get(re.sub(r'[\s_-]+', ' ', value.strip().lower())) if isinstance(value, str) else None


def says(value, options):
    for option in options:
        if isinstance(option, str) and isinstance(value, str):
            if option.strip().lower() == value.strip().lower():
                return True
        # True equals 1 in Python, and an owner count of 1 must not pass a yes-or-no must-have.
        elif type(option) is type(value) and option == value:
            return True
    return False


def plain(value):
    return 'Yes' if value is True else 'No' if value is False else str(value)


def humanize(field):
    text = str(field).replace('_', ' ')
    return text[:1].upper() + text[1:]


def inside(label):
    """A label as it reads in the middle of a sentence. Names such as VIN keep their capitals."""
    return label if label[1:2].isupper() else label[:1].lower() + label[1:]


def car_name(car):
    words = [str(car[key]) for key in ('year', 'make', 'model') if car.get(key)]
    power = car.get('powertrain')
    if isinstance(power, str) and power and power.lower() not in ('gas', 'gasoline'):
        words.append(power)
    return ' '.join(words) or 'Car ' + str(car.get('vin', ''))


def is_gone(car):
    return 'unavailable' in str(car.get('status') or '').lower()


def requirement_specs(must_haves):
    own = [dict(field=item['field'], label=item['label'], pass_=item.get('pass', [True]),
                fail=item.get('fail', [False] if 'pass' not in item else []), since=STEPS[0], own=True,
                bad='Fails: ' + inside(item['label']))
           for item in must_haves or []]
    named = {spec['field'] for spec in own}
    return own + [dict(spec, own=False) for spec in STANDING if spec['field'] not in named]


def field_label(field, must_haves):
    return next((spec['label'] for spec in requirement_specs(must_haves) if spec['field'] == field), humanize(field))


def conflict_options(conflicts, field):
    """Every value the sources gave for one field, the recorded one first, each with the source it came from."""
    options = []
    for conflict in conflicts:
        if conflict.get('field') != field:
            continue
        for side in ('previous', 'incoming'):
            if not any(type(o['value']) is type(conflict[side]) and o['value'] == conflict[side] for o in options):
                options.append(dict(value=conflict[side], source=conflict.get(side + '_source')))
    return options


def price_changes(changes, vin):
    found = []
    for row in changes:
        if row.get('entity_id') == vin and row.get('kind') == 'updated':
            change = row['detail'].get('differences', {}).get('asking_price')
            before, after = (amount(change.get('previous')), amount(change.get('current'))) if change else (None, None)
            if before and after:
                found.append(dict(previous=before, current=after, at=row['timestamp']))
    return found


def listing_age(car, observations, now):
    """Use the dealer's own date when there is one. Any other first sighting only proves a minimum."""
    seen = [row for row in observations if row.get('vin') == car.get('vin')
            and (not row.get('dealer_id') or not car.get('dealer_id') or row['dealer_id'] == car['dealer_id'])]
    dealer_dates = [value for value in [car.get('listing_date')] + [row.get('dealer_listed_date') for row in seen]
                    if hours_since(value, now) is not None]
    if dealer_dates:
        first, at_least, source = dealer_dates[0], False, "the dealer's own date"
    else:
        sightings = [(car.get('listing_first_seen_at'), car.get('listing_first_seen_source') or 'our first sighting')]
        sightings += [(row.get('observed_at'), 'our first sighting') for row in seen]
        sightings = [pair for pair in sightings if hours_since(pair[0], now) is not None]
        if not sightings:
            return None
        first, source = min(sightings, key=lambda pair: moment(pair[0]))
        at_least = True
    days = int(hours_since(first, now) // 24)
    bands = ((15, 'fresh'), (31, 'established'), (46, 'aging'), (61, 'longer exposure'))
    band = next((name for limit, name in bands if days < limit), 'extended exposure')
    if at_least and days < 61:
        band += ' or longer'
    return dict(days=days, at_least=at_least, source=source, since=stamped(first), band=band)


def readable(state):
    """A copy in which a badly shaped field reads as not recorded, so one bad record cannot blank the whole screen."""
    fixed = dict(state)
    for table, fields in TEXT_FIELDS.items():
        fixed[table] = [dict(row, **{field: str(row[field]) if isinstance(row[field], (str, int, float))
                                     and not isinstance(row[field], bool) else None for field in fields if field in row})
                        for row in state[table]]
    for car in fixed['vehicles']:
        if isinstance(car.get('questions'), str):
            car['questions'] = [car['questions']]
        for field, kind in (('questions', list), ('negotiation_evidence', list), ('score_reasons', dict)):
            if not isinstance(car.get(field), kind):
                car[field] = kind()
    return fixed


def build(state, config, now, since=None, loaded=None):
    """Return everything the Cars screen draws. `state` holds the raw tables and `now` an aware datetime."""
    state = readable(state)
    evidence, dealers = {}, {row.get('id'): row for row in state['dealers']}
    for row in state['evidence']:
        evidence.setdefault(row.get('vin'), []).append(row)
    window = moment(since)
    first_visit = window is None or window > now
    window = now - timedelta(days=7) if first_visit else window
    must_haves = config.get('must_haves')
    recent = recent_changes(state, window, must_haves)
    cars = [describe(car, state, config, evidence.get(car.get('vin'), []), dealers.get(car.get('dealer_id')), now)
            for car in state['vehicles']]
    for car in cars:
        car['changed'] = any(car['vin'] == item['vin'] for item in recent)
    preferred = (config.get('preferred_powertrain') or '').strip().lower()
    cars.sort(key=lambda car: (not preferred or (car['powertrain'] or '').lower() != preferred,
                               -(car['score'] or {}).get('earned', -1), car['name']))
    queue, later = open_questions(cars)
    imports = [row['timestamp'] for row in state['changes'] if row.get('kind') in ('added', 'updated')]
    checks = [hours_since(row.get('inventory_last_checked_at'), now) for row in state['dealers']]
    checked = [hours for hours in checks if hours is not None]
    due = [hours for hours in checked if hours > DEALER_HOURS]
    view = dict(now=now.isoformat(), last_research_at=max(imports, default=None), cars=cars, queue=queue,
                queue_later=later, groups=groups(cars, config),
                since=dict(first_visit=first_visit, start=window.isoformat(), changes=recent),
                dealers=dict(total=len(state['dealers']), checked=len(checked), due=len(due)),
                rubric=config['weights'], must_haves_set_up=must_haves is not None)
    if view['last_research_at']:
        view['last_research_ago'] = ago(hours_since(view['last_research_at'], now))
    if moment(loaded):
        view['since_load'] = recent_changes(state, moment(loaded), must_haves, everything=True)
    view['empty'] = None if cars else why_empty(view['dealers'])
    view['queue_empty'] = None if queue or not cars else why_no_questions(cars, must_haves)
    return view


def why_empty(dealers):
    if not dealers['total']:
        return ('No research has been saved yet. Copy search-brief.md to my-search/search-brief.md and fill it in, '
                'then ask your agent to read AGENTS.md and start the search.')
    if not dealers['checked']:
        return f"{dealers['total']} dealers are on the list, but none has been checked for cars yet."
    return (f"{dealers['checked']} of {dealers['total']} dealers have been checked, and none has a matching car. "
            'The search is never widened without asking you.')


def why_no_questions(cars, must_haves):
    if must_haves is None:
        return ('Your must-haves are not set up, so no car can be approved. Ask your agent to add them to '
                'service/config.json, then restart the service.')
    waiting = sum(car['group'] != 'aside' and not car['answer'] for car in cars)
    if not waiting:
        return 'You have answered every open question.'
    return (f"{waiting} {'car needs' if waiting == 1 else 'cars need'} a recheck or a missing fact first. "
            "That is your agent's work.")


def recent_changes(state, start, must_haves, everything=False):
    """Price moves, new cars, disagreements and vanished listings after `start`, newest first.

    With `everything`, a car whose other findings changed is listed too, so a reload never says nothing changed
    when something did."""
    cars = {car['vin']: car for car in state['vehicles']}
    found = []
    for row in state['changes']:
        car = cars.get(row.get('entity_id'))
        stamp = moment(row.get('timestamp'))
        if car is None or stamp is None or stamp <= start or row.get('kind') not in ('added', 'updated'):
            continue
        item, known = dict(vin=car['vin'], name=car_name(car), at=row['timestamp']), len(found)
        changes = row['detail'].get('differences', {})
        if row['kind'] == 'added':
            found.append(dict(item, kind='new_car', text='found'))
            continue
        price = changes.get('asking_price') or {}
        before, after = amount(price.get('previous')), amount(price.get('current'))
        if before and after:
            found.append(dict(item, kind='price_cut' if after < before else 'price_rise',
                              text=f'{money(before)} to {money(after)}'))
        elif after or before:
            found.append(dict(item, kind='price_added' if after else 'price_removed', text=money(after or before)))
        if len((changes.get('conflicts') or {}).get('current') or []) > len((changes.get('conflicts') or {}).get('previous') or []):
            fields = {c['field'] for c in changes['conflicts']['current']}
            found.append(dict(item, kind='conflict', text='sources disagree about '
                              + ', '.join(sorted(inside(field_label(field, must_haves)) for field in fields))))
        status = changes.get('status')
        if status and is_gone(dict(status=status.get('current'))) != is_gone(dict(status=status.get('previous'))):
            gone = is_gone(dict(status=status.get('current')))
            found.append(dict(item, kind='gone' if gone else 'back',
                              text='listing page is gone, which does not prove it sold' if gone else 'listing is back'))
        if everything and len(found) == known:
            found.append(dict(item, kind='updated', text='rechecked' if set(changes) <= ROUTINE_FIELDS else 'findings updated'))
    return sorted(found, key=lambda item: item['at'], reverse=True)


def source_links(rows, now):
    links = []
    for row in rows:
        saved = bool(row.get('file'))
        links.append(dict(id=row.get('id'), name=row.get('source') or row.get('claim') or 'Source', claim=row.get('claim'),
                          label=row.get('status') or 'Not labeled', url=web_link(row.get('source_url')),
                          file=saved, checked_at=stamped(row.get('retrieved_at')),
                          checked_ago=ago(hours_since(row.get('retrieved_at'), now))))
    return links


def supporting(rows, *names):
    return [row['id'] for row in rows if isinstance(row.get('supports'), list) and set(names) & set(map(str, row['supports']))]


def requirements(car, config, rows, disputed):
    results = []
    for spec in requirement_specs(config.get('must_haves')):
        fields = [spec['field']] + ([spec['also']] if spec.get('also') else [])
        values = [car[field] for field in fields if car.get(field) is not None]
        if disputed & set(fields):
            result = 'disputed'
        elif any(says(value, spec['fail']) for value in values):
            result = 'fail'
        elif any(says(value, spec['pass_']) for value in values):
            result = 'pass'
        else:
            # A value that is on neither list proves nothing, so it waits for the person rather than failing the car.
            result = 'unknown'
        results.append(dict(field=spec['field'], label=spec['label'], result=result, bad=spec['bad'], own=spec['own'], since=spec['since'],
                            value=plain(values[0]) if values else None,
                            evidence=supporting(rows, *fields),
                            sourced=bool(supporting(rows, *fields) or set(fields) & set(car.get('fact_sources') or {}))))
    return results


def must_have_line(checks):
    """The one line a car's row says about must-haves. Any failure outranks everything else."""
    failed = [check['bad'] for check in checks if check['result'] == 'fail']
    if failed:
        return dict(tone='fail', text=', '.join(failed))
    own = [check for check in checks if check['own']]
    unsure = [check['label'] for check in checks if check['result'] == 'disputed' or (check['own'] and check['result'] == 'unknown')]
    if unsure:
        return dict(tone='open', text=(', '.join([unsure[0]] + [inside(label) for label in unsure[1:]]) if len(unsure) < 3
                                       else f'{len(unsure)} must-haves') + ' not confirmed')
    return dict(tone='pass', text=f'All {len(own)} must-haves' if len(own) > 1 else own[0]['label']) if own else None


def blockers(car, step, checks, conflicts, config):
    """Reasons this car cannot be approved at this step, most decisive first. An empty list means it can be."""
    reasons = []
    if car.get('stage') == 'rejected':
        reasons.append('It was rejected: ' + str(car.get('rejected_reason') or 'no reason recorded') + '.')
    reasons += [f"It fails a must-have: {check['label']}." if check['own'] else f"It fails a check made on every car: {inside(check['bad'])}."
                for check in checks if check['result'] == 'fail']
    reasons += [f"Sources disagree about: {conflict['label']}. Settle that first." for conflict in conflicts]
    if config.get('must_haves') is None:
        reasons.append('Your must-haves are not set up. Add them to service/config.json (an empty list if you have none).')
    needed = [check for check in checks if check['result'] != 'disputed'
              and STEPS.index(check['since']) <= STEPS.index(step)]
    reasons += [f"Not confirmed yet: {check['label']}." for check in needed if check['result'] == 'unknown']
    if step != STEPS[0]:
        reasons += [f"No source is linked for: {check['label']}." for check in needed
                    if check['result'] == 'pass' and not check['sourced']]
    if is_gone(car):
        reasons.append('Its listing is gone. It needs a recheck first.')
    return reasons


def decisions_for(vin, state):
    return sorted((dict(row, word=decision_word(row.get('decision'))) for row in state['decisions']
                   if row.get('entity_id') == vin), key=lambda row: row.get('timestamp', ''))


def news_after(vin, stamp, state):
    """True when a finding arrived for this car after `stamp`, not counting a routine 'still listed' check."""
    owners = {row.get('id'): row.get('vin') for row in state['evidence']}
    return any(row.get('timestamp', '') > stamp and row.get('kind') in ('added', 'updated')
               and vin in (row.get('entity_id'), owners.get(row.get('entity_id')))
               and set(row['detail'].get('fields', [])) - ROUTINE_FIELDS for row in state['changes'])


def current_answer(vin, step, history, state):
    """The person's standing answer for this step, or None when they need to be asked (again)."""
    last = next((row for row in reversed(history) if row['word'] and row['word'] != 'settle'), None)
    if last and last['word'] == 'reject':
        return last
    here = next((row for row in reversed(history) if row['word'] and row.get('gate') == step), None)
    if here is None or here['word'] == 'hold':
        return here
    if here['word'] == 'more_evidence' and news_after(vin, here['timestamp'], state):
        return None
    if any(row['word'] == 'settle' and row['timestamp'] > here['timestamp'] for row in history):
        return None
    return here


def group_of(car, step, answer, blocks, failed):
    if car.get('stage') == 'rejected' or failed or is_gone(car) or (answer and answer['word'] == 'reject'):
        return 'aside'
    approved = bool(answer and answer['word'] == 'approve' and not blocks)
    if step == 'deeper-checks':
        return 'checking' if approved else 'found'
    return 'ready' if step == 'documents' and not approved else 'finalists'


def tags(car, group, answer, failed, conflicts, seen):
    found = []
    if car.get('stage') == 'rejected':
        found.append(dict(text='Rejected', tone='quiet'))
    elif answer and answer['word'] == 'reject':
        found.append(dict(text='You rejected it', tone='quiet'))
    elif failed:
        found.append(dict(text='Fails a must-have', tone='warn'))
    if is_gone(car):
        found.append(dict(text='Listing gone', tone='quiet', note='Not proof it sold'))
    if conflicts:
        found.append(dict(text='Sources disagree', tone='warn'))
    if group != 'aside':
        if answer and answer['word'] != 'approve':
            found.append(dict(text='On hold' if answer['word'] == 'hold' else 'More evidence asked for', tone='quiet'))
        if seen['due']:
            found.append(dict(text='Recheck due', tone='warn'))
    return found


def describe(car, state, config, rows, dealer, now):
    vin = car['vin']
    dealer = dealer or {}
    history = decisions_for(vin, state)
    step = STAGE_STEP.get(car.get('stage'), STEPS[0])
    open_conflicts = car.get('conflicts') or []
    disputed = {conflict['field'] for conflict in open_conflicts}
    conflicts = [dict(field=field, label=field_label(field, config.get('must_haves')),
                      options=[dict(value=option['value'], text=plain(option['value']),
                                    source=(option['source'] or {}).get('name'), url=web_link((option['source'] or {}).get('url')))
                               for option in conflict_options(open_conflicts, field)])
                 for field in sorted(disputed)]
    checks = requirements(car, config, rows, disputed)
    failed = any(check['result'] == 'fail' for check in checks)
    blocks = blockers(car, step, checks, conflicts, config)
    answer = current_answer(vin, step, history, state)
    group = group_of(car, step, answer, blocks, failed)
    for conflict in conflicts:
        asked = next((row for row in reversed(history) if row.get('gate') == 'conflict:' + conflict['field']), None)
        conflict['waiting'] = bool(asked and asked['word'] == 'more_evidence' and not news_after(vin, asked['timestamp'], state))
    hours = hours_since(car.get('last_confirmed_active_at'), now)
    limit = PROMISING_HOURS if group in ('checking', 'ready', 'finalists') else OTHER_HOURS
    seen = dict(at=stamped(car.get('last_confirmed_active_at')) if hours is not None else None, ago=ago(hours), limit=limit,
                due=group != 'aside' and (hours is None or hours > limit))
    prices = price_changes(state['changes'], vin)
    scores, reasons = car.get('scores') or {}, car['score_reasons']
    return dict(
        vin=vin, name=car_name(car), trim=car.get('trim'), powertrain=car.get('powertrain'), make_model=' '.join(
            str(car[key]) for key in ('make', 'model') if car.get(key)) or None,
        stock_number=car.get('stock_number'), mileage=amount(car.get('mileage')), owners=amount(car.get('owners')), group=group,
        gone=is_gone(car),
        step=dict(key=step, **STEP_TEXT[step]), blocks=blocks, can_approve=not blocks,
        tags=tags(car, group, answer, failed, conflicts, seen), summary=car.get('summary'), key_concern=car.get('key_concern'),
        score=car.get('score'), score_problem=car.get('score_problem'),
        categories=[dict(key=key, label=CATEGORY_LABELS.get(key, humanize(key)), max=weight, points=scores.get(key),
                         reason=reasons.get(key), evidence=supporting(rows, key))
                    for key, weight in config['weights'].items()],
        confidence=dict(grade=car['confidence'], means=CONFIDENCE.get(car['confidence']))
        if car.get('confidence') else None,
        must_haves=checks, must_have_line=must_have_line(checks), conflicts=conflicts,
        prices=dict(asking=dict(value=amount(car.get('asking_price')), at=stamped(car.get('asking_price_at'))),
                    estimated=dict(value=amount(car.get('estimated_otd')), at=stamped(car.get('estimated_otd_at')),
                                   basis=car.get('estimated_otd_basis')),
                    written=dict(value=amount(car.get('written_otd')), at=stamped(car.get('written_otd_at'))),
                    changes=prices, evidence=supporting(rows, 'asking_price', 'price')),
        questions=[str(text) for text in car['questions']],
        price_evidence=[dict(summary=item.get('summary'), strength=item.get('strength'), url=web_link(item.get('url')),
                             limitations=item.get('limitations'))
                        for item in car['negotiation_evidence'] if isinstance(item, dict)],
        listing_url=web_link(car.get('listing_url')), history_url=web_link(car.get('carfax_url')),
        listing_age=listing_age(car, state['observations'], now), seen=seen, sources=source_links(rows, now),
        dealer=dict(id=car.get('dealer_id'), name=dealer.get('name') or car.get('dealer_name'), phone=dealer.get('phone'),
                    phone_url=phone_link(dealer.get('phone')), phone_source=web_link(dealer.get('phone_source_url')),
                    minutes=amount(dealer.get('drive_time_minutes')), miles=amount(dealer.get('distance_miles'))),
        answer=answer and dict(decision=answer['word'], at=answer['timestamp'], step=answer.get('gate')),
        notes=[row for row in state['notes'] if row.get('entity_id') == vin][::-1],
        decisions=[history_line(row, config) for row in reversed(history)])


def history_line(row, config):
    line = dict(at=row.get('timestamp'), note=row.get('note'), origin=row.get('origin') or None)
    gate = str(row.get('gate') or '')
    if row['word'] == 'settle':
        values = '; '.join(f"{(option.get('source') or {}).get('name') or 'Unnamed source'}: {plain(option['value'])}"
                           for option in row.get('values', []))
        return dict(line, text=f"Settled {inside(field_label(row.get('field'), config.get('must_haves')))} as "
                               f"{plain(row.get('chosen'))}", detail=values)
    if gate.startswith('conflict:'):
        about = inside(field_label(gate[len('conflict:'):], config.get('must_haves')))
    else:
        about = STEP_TEXT[gate]['label'].lower() if gate in STEP_TEXT else gate
    words = {'approve': 'Approved', 'hold': 'Put on hold', 'reject': 'Rejected', 'more_evidence': 'Asked for more evidence'}
    return dict(line, text=f"{words.get(row['word'], str(row.get('decision')))}: {about}")


def open_questions(cars):
    """Only what the person alone can answer. Missing facts and overdue rechecks are the agent's work, not questions."""
    disputes, choices = [], []
    for car in cars:
        if car['group'] == 'aside':
            continue
        item = dict(vin=car['vin'], name=car['name'])
        for conflict in car['conflicts']:
            if not conflict['waiting']:
                told = '. '.join(f"{option['source'] or 'Unnamed source'} says {option['text']}" for option in conflict['options'])
                needed = any(check['result'] == 'disputed' for check in car['must_haves'])
                disputes.append(dict(item, kind='conflict', field=conflict['field'], options=conflict['options'],
                                     question=f"Which source is right about {inside(conflict['label'])}?",
                                     why=f"{told}. " + ('It is a must-have, so this car waits.' if needed
                                                        else 'This car waits until you pick.')))
        if car['answer'] or car['blocks'] or car['seen']['due']:
            continue
        step = car['step']
        choices.append(dict(item, kind='step', step=step['key'], question=step['question'], why=case_for(car)))
    choices.sort(key=lambda item: -STEPS.index(item['step']))
    first = [item for item in choices if item['step'] == STEPS[0]]
    held_back = first[QUEUE_BATCH:]
    return disputes + [item for item in choices if item not in held_back], len(held_back)


def case_for(car):
    parts = []
    if car['prices']['changes']:
        last = car['prices']['changes'][-1]
        if last['current'] < last['previous']:
            parts.append(f"Price fell {money(last['previous'] - last['current'])}.")
    unchecked = [inside(category['label']) for category in car['categories'] if category['points'] is None]
    if unchecked:
        parts.append('Not checked yet: ' + ', '.join(unchecked) + '.')
    if car['key_concern']:
        parts.append('Main concern: ' + str(car['key_concern']).rstrip('.') + '.')
    parts.append(car['step']['next'])
    return ' '.join(parts)


def groups(cars, config):
    preferred = config.get('preferred_powertrain')
    order = f'{preferred} first, as your brief asks' if preferred else None
    titles = (('finalists', 'Finalists', 'Approved by you. Nobody has been contacted.', None),
              ('ready', 'Ready for documents', None, 'None yet. A car gets here after its deeper checks.'),
              ('checking', 'Approved for deeper checks', 'Waiting for your agent to run them.', None),
              ('found', 'Found, waiting for deeper checks', order, 'None. Every car found so far has moved on or was set aside.'),
              ('aside', 'Set aside', None, None))
    return [dict(key=key, title=title, note=note, empty=empty, cars=[car['vin'] for car in cars if car['group'] == key])
            for key, title, note, empty in titles
            if empty or any(car['group'] == key for car in cars)]


def evidence_request(car, note):
    """What to put in the request handed to the agent when the person asks for more evidence."""
    wanted = [check['label'] for check in car['must_haves'] if check['result'] in ('unknown', 'disputed') and check['own']]
    wanted += [category['label'] for category in car['categories'] if category['points'] is None]
    return f"{car['name']} (VIN {car['vin']}): " + (note.strip() or 'find evidence for ' + (', '.join(map(inside, wanted)) or 'its open facts'))
