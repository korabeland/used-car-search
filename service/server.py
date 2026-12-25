#!/usr/bin/env python3
"""Local-only, dependency-free used-car research database and API server."""
import argparse
import csv
import hashlib
import io
import json
import math
import re
import sqlite3
import sys
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

# A program that loads this file by its path, as the tests do, does not get this folder on its import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import car_view
import tabs_view

DEFAULT_CONFIG = dict(
    weights=dict(history=18, service=22, price=15, mileage=10, powertrain=10,
                 ownership=5, condition=10, fit=7, dealer=3),
    critical_fields=['drivetrain', 'title', 'title_status', 'structural_damage', 'flood', 'odometer_conflict'])
TABLES = ('vehicles', 'dealers', 'evidence', 'observations', 'decisions', 'changes', 'research_requests', 'notes')
# Fixed here because Windows can report .js as plain text, which a browser told not to guess will refuse to run.
PAGE_TYPES = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
              '.js': 'text/javascript; charset=utf-8', '.svg': 'image/svg+xml'}
# Saved reports by how the file really starts, so a renamed web page is never sent as a report.
REPORT_TYPES = {'.pdf': ('application/pdf', b'%PDF-'), '.png': ('image/png', b'\x89PNG\r\n\x1a\n'),
                '.jpg': ('image/jpeg', b'\xff\xd8\xff'), '.jpeg': ('image/jpeg', b'\xff\xd8\xff')}
# The page may load its own files and nothing else, so text from a listing can never call out or run.
PAGE_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
CONFLICT_STATUS = 'Needs conflict review'
VIN = re.compile(r'^[A-HJ-NPR-Z0-9]{17}$')

def now():
    return datetime.now(timezone.utc).isoformat()

def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)

def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError('config must be a JSON object')
    weights = config.get('weights')
    if not isinstance(weights, dict) or not weights:
        raise ValueError('weights must be a non-empty object')
    for key, points in weights.items():
        if (isinstance(points, bool) or not isinstance(points, (int, float))
                or (isinstance(points, float) and not math.isfinite(points)) or points <= 0):
            raise ValueError('weight for ' + key + ' must be a positive number')
    fields = config.get('critical_fields')
    if not isinstance(fields, list) or not all(isinstance(field, str) and field for field in fields):
        raise ValueError('critical_fields must be a list of non-empty strings')
    result = dict(weights=dict(weights), critical_fields=list(fields))
    if 'must_haves' in config:
        result['must_haves'] = validate_must_haves(config['must_haves'])
    if 'preferred_powertrain' in config:
        if not isinstance(config['preferred_powertrain'], str):
            raise ValueError('preferred_powertrain must be a string')
        result['preferred_powertrain'] = config['preferred_powertrain']
    return result

def validate_must_haves(items):
    if not isinstance(items, list):
        raise ValueError('must_haves must be a list')
    for item in items:
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key].strip()
                                                 for key in ('field', 'label')):
            raise ValueError('Each must-have needs a field and a label')
        if set(item) - {'field', 'label', 'pass', 'fail'}:
            raise ValueError('A must-have accepts field, label, pass and fail only: ' + item['field'])
        for key in ('pass', 'fail'):
            if key in item and (not isinstance(item[key], list) or not item[key]
                                or not all(isinstance(value, (str, bool, int, float)) for value in item[key])):
                raise ValueError(f"{key} for must-have {item['field']} must be a non-empty list of values")
    if len({item['field'] for item in items}) != len(items):
        raise ValueError('Each must-have needs its own field')
    return [dict(item) for item in items]

def load_config(path, required=False):
    try:
        text = Path(path).read_text(encoding='utf-8')
    except FileNotFoundError:
        if required:
            raise ValueError(f'Config file not found: {path}')
        return validate_config(DEFAULT_CONFIG)
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f'Cannot read config {path}: {error}')
    try:
        return validate_config(json.loads(text))
    except ValueError as error:
        raise ValueError(f'Invalid config {path}: {error}')

def score(value, weights=None):
    weights = DEFAULT_CONFIG['weights'] if weights is None else weights
    if not isinstance(value, dict) or set(value) - set(weights):
        raise ValueError('scores must be an object using the published rubric keys')
    for key, points in value.items():
        if points is not None and (isinstance(points, bool) or not isinstance(points, (int, float))
                                   or not 0 <= points <= weights[key]):
            raise ValueError('Invalid score for ' + key)
    total = sum(weights.values())
    earned = sum(points for points in value.values() if points is not None)
    checkable = sum(weights[key] for key, points in value.items() if points is not None)
    return dict(earned=earned, checkable=checkable, coverage=round(100 * checkable / total),
                max=earned + total - checkable)

class Store:
    def __init__(self, path, config=None):
        config = validate_config(DEFAULT_CONFIG if config is None else config)
        self.config = config
        self.weights = config['weights']
        # A must-have is always protected, so a later listing cannot quietly turn a failed one into a pass.
        self.critical_fields = list(dict.fromkeys(
            config['critical_fields'] + [item['field'] for item in config.get('must_haves', [])]))
        self.demo = False
        self.clock = now
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        for table in TABLES:
            self.db.execute(f'CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        self.db.commit()

    def rows(self, table):
        return [json.loads(row[0]) for row in self.db.execute(f'SELECT data FROM {table} ORDER BY rowid')]

    def put(self, table, key, row):
        self.db.execute(f'INSERT OR REPLACE INTO {table} VALUES (?, ?)', (key, encoded(row)))

    def event(self, entity, kind, detail):
        stamp = self.clock()
        row = dict(id=hashlib.sha256((stamp + entity + kind).encode()).hexdigest(),
                   entity_id=entity, kind=kind, detail=detail, timestamp=stamp)
        self.put('changes', row['id'], row)

    def state(self):
        with self.lock:
            result = {table: self.rows(table) for table in TABLES}
            for vehicle in result['vehicles']:
                try:
                    vehicle['score'] = score(vehicle.get('scores', {}), self.weights)
                except ValueError:
                    # Stored scores predate a config change; withhold the summary rather than guess.
                    unknown = sorted(set(vehicle.get('scores', {})) - set(self.weights))
                    vehicle['score'] = vehicle['score_summary'] = None
                    vehicle['score_problem'] = ('Stored scores do not fit the current rubric'
                                                + (' (unknown categories: ' + ', '.join(unknown) + ')' if unknown else '')
                                                + '; re-score this vehicle.')
                    continue
                vehicle['score_summary'] = {**vehicle['score'], 'maximum': vehicle['score']['max']}
            stamps = [row.get('timestamp', '') for row in result['changes']]
            result.update(updated_at=max(stamps, default=None), rubric=dict(self.weights))
            return result

    def view(self, since=None, loaded=None, at=None):
        current = datetime.now(timezone.utc) if at is None else at
        if self.demo:
            # Nobody has visited the demo before, so it plays someone who last looked a week before it started.
            since = (car_view.moment(self.demo) - timedelta(days=7)).isoformat()
        state = self.state()
        view = car_view.build(state, self.config, current, since, loaded)
        return dict(tabs_view.build(view, state, self.config, current), demo=self.demo)

    def export(self, table):
        """One table as a CSV file. A value a spreadsheet would run as a formula is kept as text."""
        rows = self.state()[table]
        if self.demo:
            # A downloaded file has no banner, so every row says it is invented, the log and decisions included.
            rows = [dict(row, demo=True) for row in rows]
        columns = sorted({key for row in rows for key in row}) or ['vin' if table == 'vehicles' else 'id']
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(map(spreadsheet_text, columns))
        writer.writerows([spreadsheet_text(row.get(key)) for key in columns] for row in rows)
        # Excel reads accents and dashes wrongly unless the file starts with this mark.
        return stream.getvalue().encode('utf-8-sig')

    def settlements(self, vin):
        return [row for row in self.rows('decisions') if row.get('entity_id') == vin and row.get('decision') == 'settle']

    def import_batch(self, batch):
        if not isinstance(batch, dict) or set(batch) - set(TABLES[:4]):
            raise ValueError('Import accepts vehicles, dealers, evidence, observations only')
        prepared = []
        for table, rows in batch.items():
            if not isinstance(rows, list):
                raise ValueError(table + ' must be an array')
            for source in rows:
                if not isinstance(source, dict):
                    raise ValueError('Each record must be an object')
                row = dict(source)
                if table == 'vehicles':
                    if not isinstance(row.get('vin'), str) or not VIN.fullmatch(row['vin']):
                        raise ValueError('Every vehicle requires a valid 17-character VIN')
                    if 'scores' in row:
                        score(row['scores'], self.weights)
                    key = row['vin']
                    row.pop('score', None)
                    row.pop('score_summary', None)
                    row.pop('conflicts', None)
                    row.pop('fact_sources', None)
                    source_named(row.get('fact_source'))
                else:
                    if 'vin' in row and (not isinstance(row['vin'], str) or not VIN.fullmatch(row['vin'])):
                        raise ValueError('Invalid record VIN')
                    if table == 'observations' and not row.get('id'):
                        row['id'] = hashlib.sha256(encoded(row).encode()).hexdigest()
                    key = row.get('id')
                    if not isinstance(key, str) or not key.strip():
                        raise ValueError(table + ' requires a nonempty string id')
                encoded(row)
                prepared.append((table, key, row))
        count = 0
        with self.lock, self.db:
            for table, key, row in prepared:
                previous = self.db.execute(f'SELECT data FROM {table} WHERE id=?', (key,)).fetchone()
                old = json.loads(previous[0]) if previous else {}
                source = row.pop('fact_source', None) if table == 'vehicles' else None
                merged = {**old, **row}
                if table == 'vehicles':
                    if 'scores' in row:
                        merged['scores'] = {**old.get('scores', {}), **row['scores']}
                    conflicts = list(old.get('conflicts', []))
                    sources = dict(old.get('fact_sources', {}))
                    settled = self.settlements(key) if old else []
                    for field in self.critical_fields:
                        if row.get(field) is None:
                            if old.get(field) is not None:
                                merged[field] = old[field]
                        elif old.get(field) is None or same(old[field], row[field]):
                            if source:
                                sources.setdefault(field, source)
                        else:
                            merged[field] = old[field]
                            if already_settled(settled, field, old[field], row[field], source):
                                continue
                            conflict = dict(field=field, previous=old[field], incoming=row[field])
                            if not any(all(same(known.get(k), v) for k, v in conflict.items()) for known in conflicts):
                                named = dict(previous_source=sources.get(field), incoming_source=source)
                                conflicts.append({**conflict, **{k: v for k, v in named.items() if v}})
                    if sources:
                        merged['fact_sources'] = sources
                    if conflicts:
                        merged['conflicts'] = conflicts
                        merged['review_status'] = CONFLICT_STATUS
                if merged != old:
                    self.put(table, key, merged)
                    differences = {field: {'previous': old.get(field), 'current': merged.get(field)}
                                   for field in set(old) | set(merged) if old.get(field) != merged.get(field)}
                    detail = dict(table=table, fields=sorted(differences), differences=differences)
                    self.event(key, 'updated' if previous else 'added', dict(detail, source=source) if source else detail)
                    count += 1
        return dict(changed=count)

    def decision(self, body):
        if not isinstance(body, dict) or not all(isinstance(body.get(k), str) and body[k].strip()
                                              for k in ('entity_id', 'decision', 'gate')):
            raise ValueError('Decision requires entity_id, decision, and gate strings')
        row = {key: body.get(key, '') for key in ('entity_id', 'decision', 'gate', 'note', 'origin')}
        if not all(isinstance(row[key], str) for key in ('note', 'origin')):
            raise ValueError('note and origin must be strings')
        with self.lock, self.db:
            car = next((car for car in self.view()['cars'] if car['vin'] == row['entity_id']), None)
            if car or VIN.fullmatch(row['entity_id']):
                word = car_view.decision_word(row['decision'])
                if word not in ('approve', 'hold', 'reject', 'more_evidence'):
                    raise ValueError('A decision about a car must be approve, hold, reject or more_evidence')
                if word == 'approve':
                    self.check_approval(car, row)
                row['decision'] = word
            row['timestamp'] = self.clock()
            row['id'] = hashlib.sha256(encoded(row).encode()).hexdigest()
            self.put('decisions', row['id'], row)
            self.event(row['entity_id'], 'decision', row)
            if car and row['decision'] == 'more_evidence':
                return dict(row, request=self.request(dict(scope=car_view.evidence_request(car, row['note']))))
        return row

    def check_approval(self, car, row):
        if car is None:
            raise ValueError('Not approved. No saved car has this VIN, so its must-haves cannot be checked')
        if row['gate'] != car['step']['key']:
            raise ValueError(f"Not approved. This car's next step is {car['step']['key']}, not {row['gate']}")
        if car['blocks']:
            raise ValueError('Not approved. ' + ' '.join(car['blocks']))
        if not row['origin'].strip():
            raise ValueError('Not approved. Say in origin where the person gave this answer')

    def settle(self, body):
        """Close a source disagreement with the value the person picked, keeping every value and source on record."""
        if not isinstance(body, dict) or not all(isinstance(body.get(k), str) and body[k].strip()
                                                 for k in ('entity_id', 'field', 'origin')) or 'value' not in body:
            raise ValueError('Settling requires entity_id, field, value and origin')
        if not isinstance(body.get('note', ''), str):
            raise ValueError('note must be a string')
        vin, field = body['entity_id'], body['field']
        with self.lock, self.db:
            found = self.db.execute('SELECT data FROM vehicles WHERE id=?', (vin,)).fetchone()
            vehicle = json.loads(found[0]) if found else {}
            options = car_view.conflict_options(vehicle.get('conflicts', []), field)
            if not options:
                raise ValueError('There is no open disagreement about ' + field + ' for this car')
            # A value that arrived after the person looked must not be closed by an answer that never saw it.
            shown = body.get('shown', [option['value'] for option in options])
            if not isinstance(shown, list) or len(shown) != len(options) or not all(
                    any(same(value, option['value']) for value in shown) for option in options):
                raise ValueError('The sources changed since this was shown. Reload and pick again')
            chosen = next((option for option in options if same(option['value'], body['value'])), None)
            if chosen is None:
                raise ValueError('Pick one of the values the sources gave')
            updated = dict(vehicle, conflicts=[c for c in vehicle['conflicts'] if c['field'] != field])
            updated[field] = chosen['value']
            if chosen['source']:
                updated['fact_sources'] = {**vehicle.get('fact_sources', {}), field: chosen['source']}
            if not updated['conflicts']:
                del updated['conflicts']
                if updated.get('review_status') == CONFLICT_STATUS:
                    del updated['review_status']
            row = dict(entity_id=vin, decision='settle', gate='conflict:' + field, field=field, chosen=chosen['value'],
                       chosen_source=chosen['source'], values=options, note=body.get('note', ''), origin=body['origin'],
                       timestamp=self.clock())
            row['id'] = hashlib.sha256(encoded(row).encode()).hexdigest()
            self.put('vehicles', vin, updated)
            self.put('decisions', row['id'], row)
            self.event(vin, 'conflict_settled', row)
        return row

    def note(self, body):
        if not isinstance(body, dict) or not all(isinstance(body.get(k), str) and body[k].strip() for k in ('entity_id', 'note')):
            raise ValueError('A note requires entity_id and note strings')
        if not isinstance(body.get('origin', ''), str):
            raise ValueError('origin must be a string')
        row = dict(entity_id=body['entity_id'], note=body['note'].strip(), origin=body.get('origin', ''), timestamp=self.clock())
        row['id'] = hashlib.sha256(encoded(row).encode()).hexdigest()
        with self.lock, self.db:
            if not self.db.execute('SELECT 1 FROM vehicles WHERE id=?', (row['entity_id'],)).fetchone():
                raise ValueError('No saved car has this VIN')
            self.put('notes', row['id'], row)
            self.event(row['entity_id'], 'note', dict(note=row['note']))
        return row

    def request(self, body):
        if not isinstance(body, dict) or not isinstance(body.get('scope'), str) or not body['scope'].strip():
            raise ValueError('A research scope string is required')
        row = dict(scope=body['scope'], timestamp=self.clock(), status='queued_manual')
        row['prompt'] = ('Refresh car research for: ' + body['scope'] + '. Read the saved workflow and current database; '
                         'respect approved gates, research changed evidence only, retain source links and timestamps, '
                         'and import verified findings. This saved request has not started any agents.')
        row['id'] = hashlib.sha256(encoded(row).encode()).hexdigest()
        with self.lock, self.db:
            self.put('research_requests', row['id'], row)
            self.event(row['id'], 'research_requested', dict(scope=row['scope']))
        return row

    def report(self, evidence_id, folder):
        """Return the type and bytes of one saved report, or None. The caller names an evidence ID, never a path."""
        with self.lock:
            found = self.db.execute('SELECT data FROM evidence WHERE id=?', (evidence_id,)).fetchone()
        name = json.loads(found[0]).get('file') if found and folder else None
        if not isinstance(name, str) or '\x00' in name:
            return None
        base = Path(folder).resolve()
        target = (base / re.sub(r'^my-search/', '', name)).resolve()
        kind = REPORT_TYPES.get(target.suffix.lower())
        if kind is None or not target.is_relative_to(base) or not target.is_file():
            return None
        data = target.read_bytes()
        return (kind[0], data) if data.startswith(kind[1]) else None

def same(left, right):
    # True equals 1 in Python, but "yes" and a count of one are different findings.
    return left == right and isinstance(left, bool) == isinstance(right, bool)

def spreadsheet_text(value):
    value = encoded(value) if isinstance(value, (dict, list)) else value
    return "'" + value if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r')) else value

def source_named(source):
    if source is not None and (not isinstance(source, dict) or not isinstance(source.get('name'), str)
                               or not source['name'].strip()):
        raise ValueError('fact_source must be an object with a name')

def already_settled(settled, field, recorded, incoming, source):
    """True when the person already weighed this same value against the recorded one.

    A source they have not seen raises the question again, since it is new evidence rather than a repeat."""
    last = next((row for row in reversed(settled) if row['field'] == field), None)
    if last is None or not same(last['chosen'], recorded):
        return False
    known = [option for option in last['values'] if same(option['value'], incoming)]
    seen = {(option.get('source') or {}).get('name') for option in last['values']}
    return bool(known) and (source is None or source['name'] in seen)

DEMO_VIEW_AT = '2026-12-25T17:00:00+00:00'

def load_demo(path, at=None):
    """Build the invented search in memory, so the demo has no file that could be a real search."""
    demo = json.loads(Path(path).read_text(encoding='utf-8'))
    store = Store(':memory:', {**DEFAULT_CONFIG, **demo['config']})
    current = datetime.now(timezone.utc) if at is None else at
    for batch in demo['batches']:
        stamp = (current - timedelta(hours=batch['hours_ago'])).isoformat()
        store.clock = lambda stamp=stamp: stamp
        rows = {table: [dict(row, demo=True) for row in rows] for table, rows in batch['import'].items()}
        store.import_batch(demo_times(rows, current))
    store.clock = now
    store.demo = current.isoformat()
    return store

def demo_view(path, at=None):
    """Return the exact /api/view payload for the demo at a fixed UTC instant so snapshots stay reproducible."""
    stamp = datetime.fromisoformat(DEMO_VIEW_AT) if at is None else at
    token = car_view.VIEW_TZ.set(timezone.utc)
    try:
        store = load_demo(path, at=stamp)
        try:
            return store.view(at=stamp)
        finally:
            store.db.close()
    finally:
        car_view.VIEW_TZ.reset(token)

def demo_times(value, current):
    """Replace each {"hours_ago": 3} with a real time, so the demo never looks out of date."""
    if isinstance(value, dict):
        if set(value) == {'hours_ago'}:
            return (current - timedelta(hours=value['hours_ago'])).isoformat(timespec='minutes')
        return {key: demo_times(item, current) for key, item in value.items()}
    return [demo_times(item, current) for item in value] if isinstance(value, list) else value

class Handler(BaseHTTPRequestHandler):
    def reply(self, value, status=200, content_type='application/json; charset=utf-8', filename=None):
        data = value if isinstance(value, bytes) else encoded(value).encode() if content_type.startswith('application/json') else value
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', PAGE_POLICY)
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        self.wfile.write(data)

    def local_request(self, mutate=False):
        host = self.headers.get('Host', '')
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        if host not in allowed:
            self.reply({'error': 'Only the local dashboard host is allowed'}, 403)
            return False
        origin = self.headers.get('Origin')
        if (origin and origin != 'http://' + host) or (mutate and self.headers.get('Sec-Fetch-Site') == 'cross-site'):
            self.reply({'error': 'Same-origin requests only'}, 403)
            return False
        return True

    def do_GET(self):
        if not self.local_request():
            return
        url = urlparse(self.path)
        if url.path == '/api/state':
            return self.reply(self.server.store.state())
        if url.path == '/api/view':
            asked = parse_qs(url.query)
            return self.reply(self.server.store.view(asked.get('since', [None])[0], asked.get('loaded', [None])[0]))
        if url.path == '/api/report':
            report = self.server.store.report(parse_qs(url.query).get('evidence', [''])[0],
                                              getattr(self.server, 'reports_dir', None))
            if report is None:
                return self.reply({'error': 'No saved PDF or picture in my-search/ for this evidence ID'}, 404)
            return self.reply(report[1], content_type=report[0])
        if url.path == '/api/export':
            table = parse_qs(url.query).get('table', [''])[0]
            if table not in TABLES:
                return self.reply({'error': 'Invalid export table. Choose one of: ' + ', '.join(TABLES)}, 400)
            return self.reply(self.server.store.export(table), content_type='text/csv; charset=utf-8',
                              filename=('demo-' if self.server.store.demo else '') + table.replace('_', '-') + '.csv')
        if url.path.startswith('/api/'):
            return self.reply({'error': 'Unknown endpoint'}, 404)
        base = self.server.static_dir.resolve()
        target = (base / unquote(url.path).lstrip('/')).resolve()
        if not target.is_relative_to(base):
            return self.reply({'error': 'Invalid path'}, 403)
        if target.is_dir():
            target = target / 'index.html'
        if not target.is_file():
            if (base / 'index.html').is_file():
                return self.reply({'error': 'Not found'}, 404)
            return self.reply({'error': 'No dashboard is installed; use /api/state or /api/export?table=vehicles for the data'}, 404)
        import mimetypes
        kind = PAGE_TYPES.get(target.suffix.lower()) or mimetypes.guess_type(str(target))[0]
        return self.reply(target.read_bytes(), content_type=kind or 'application/octet-stream')

    def do_POST(self):
        if not self.local_request(mutate=True):
            return
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            return self.reply({'error': 'application/json required'}, 415)
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > 5 * 1024 * 1024:
                return self.reply({'error': 'Body must be between 1 byte and 5 MiB'}, 413)
            body = json.loads(self.rfile.read(length), parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite number')))
            route = urlparse(self.path).path
            store = self.server.store
            actions = {'/api/import': store.import_batch, '/api/decision': store.decision, '/api/settle': store.settle,
                       '/api/note': store.note, '/api/research-request': store.request}
            if route not in actions:
                return self.reply({'error': 'Unknown endpoint'}, 404)
            self.reply(actions[route](body))
        except (ValueError, TypeError, UnicodeDecodeError) as error:
            self.reply({'error': str(error)}, 400)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parent
    parser.add_argument('--port', type=int, default=4173)
    parser.add_argument('--db', type=Path, default=None, help='the search database (default: service/search.sqlite)')
    parser.add_argument('--static-dir', type=Path, default=root.parent / 'dashboard')
    parser.add_argument('--config', type=Path, default=None)
    parser.add_argument('--demo', action='store_true', help='show an invented search, kept in memory and never saved')
    parser.add_argument('--write-demo-view', type=Path, default=None, metavar='PATH',
                        help='write the saved demo view JSON for the public demo page and exit')
    args = parser.parse_args()
    if args.write_demo_view is not None:
        if args.demo or args.db or args.config:
            raise SystemExit('Error: --write-demo-view uses only service/demo.json and cannot be combined with '
                             '--demo, --db or --config.')
        args.write_demo_view.write_text(json.dumps(demo_view(root / 'demo.json'), indent=2, sort_keys=True,
                                                   ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
        return
    if args.demo and (args.db or args.config):
        raise SystemExit('Error: --demo shows an invented search and never opens a real one, so it cannot be used with '
                         '--db or --config.')
    try:
        config = None if args.demo else load_config(args.config or root / 'config.json', required=args.config is not None)
    except ValueError as error:
        raise SystemExit('Error: ' + str(error))
    try:
        server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    except OSError as error:
        raise SystemExit(f'Error: Cannot use port {args.port} ({error.strerror}). Stop the other program, '
                         f'or add --port with another number.')
    server.store = load_demo(root / 'demo.json') if args.demo else Store(args.db or root / 'search.sqlite', config)
    server.static_dir = args.static_dir
    server.reports_dir = None if args.demo else root.parent / 'my-search'
    address = f'http://127.0.0.1:{server.server_port}'
    print(('Demo with invented cars. Nothing is saved: ' if args.demo else 'Used-car search service: ') + address, flush=True)
    # Only for a person at a terminal: a script, a test or an agent must not make a window appear.
    if args.demo and sys.stdout.isatty():
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.store.db.close()

if __name__ == '__main__':
    main()
