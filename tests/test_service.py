import csv
import importlib.util
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlparse
import http.client
import json
import threading

path = Path(__file__).resolve().parents[1] / 'service' / 'server.py'
spec = importlib.util.spec_from_file_location('car_service', path)
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)
VIN = '1HGCM82633A004352'
OTHER_VIN = '2HGCM82633A004353'

def hours_ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = service.Store(Path(self.temp.name) / 'test.sqlite')

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def test_import_idempotent_and_decisions_preserved(self):
        batch = {'vehicles': [{'vin': VIN, 'asking_price': 24000, 'scores': {'history': 15}}]}
        self.assertEqual(self.store.import_batch(batch)['changed'], 1)
        self.store.decision(dict(entity_id=VIN, decision='hold', note='Need report', gate='shortlist'))
        count = len(self.store.state()['changes'])
        self.assertEqual(self.store.import_batch(batch)['changed'], 0)
        self.assertEqual(len(self.store.state()['changes']), count)
        self.store.import_batch({'vehicles': [{'vin': VIN, 'asking_price': 23500}]})
        state = self.store.state()
        self.assertEqual(len(state['decisions']), 1)
        self.assertEqual(state['vehicles'][0]['scores'], {'history': 15})

    def test_invalid_batch_is_atomic(self):
        with self.assertRaises(ValueError):
            self.store.import_batch({'dealers': [{'id': 'dealer-one'}], 'vehicles': [{'vin': 'invalid'}]})
        self.assertEqual(self.store.state()['dealers'], [])

    def test_unknown_scores_and_validation(self):
        self.assertEqual(service.score({}), dict(earned=0, checkable=0, coverage=0, max=100))
        self.assertEqual(service.score({'history': 15, 'service': None}), dict(earned=15, checkable=18, coverage=18, max=97))
        for bad in ({'history': 19}, {'price': -1}, {'other': 0}, {'history': True}):
            with self.assertRaises(ValueError):
                service.score(bad)

    def test_state_exposes_rubric_and_summary_without_stage(self):
        self.store.import_batch({'vehicles': [{'vin': VIN, 'scores': {'history': 15, 'fit': 7}}]})
        state = self.store.state()
        self.assertEqual(state['rubric'], service.DEFAULT_CONFIG['weights'])
        self.assertIn('fit', state['rubric'])
        self.assertNotIn('stage', state)
        self.assertIsNotNone(state['updated_at'])
        vehicle = state['vehicles'][0]
        self.assertEqual(vehicle['score_summary'], dict(earned=22, checkable=25, coverage=25, max=97, maximum=97))
        self.assertEqual(vehicle['score'], dict(earned=22, checkable=25, coverage=25, max=97))

    def test_custom_weights_change_max_and_coverage(self):
        weights = {'a': 20, 'b': 30}
        self.assertEqual(service.score({'a': 15}, weights), dict(earned=15, checkable=20, coverage=40, max=45))
        self.assertEqual(service.score({}, weights), dict(earned=0, checkable=0, coverage=0, max=50))
        self.assertEqual(service.score({'a': 20, 'b': 30}, weights), dict(earned=50, checkable=50, coverage=100, max=50))
        rounded = service.score({'a': 1}, {'a': 10, 'b': 20})
        self.assertEqual(rounded['coverage'], 33)
        self.assertIsInstance(rounded['coverage'], int)
        for bad in ({'history': 1}, {'a': 21}):
            with self.assertRaises(ValueError):
                service.score(bad, weights)

    def test_store_uses_configured_weights(self):
        weights = {'a': 20, 'b': 30}
        store = service.Store(Path(self.temp.name) / 'custom.sqlite', dict(weights=weights, critical_fields=[]))
        try:
            store.import_batch({'vehicles': [{'vin': VIN, 'scores': {'a': 15}}]})
            state = store.state()
            self.assertEqual(state['rubric'], weights)
            self.assertEqual(state['vehicles'][0]['score_summary'],
                             dict(earned=15, checkable=20, coverage=40, max=45, maximum=45))
            with self.assertRaises(ValueError):
                store.import_batch({'vehicles': [{'vin': VIN, 'scores': {'history': 5}}]})
            with self.assertRaises(ValueError):
                store.import_batch({'vehicles': [{'vin': VIN, 'scores': {'a': 21}}]})
        finally:
            store.db.close()

    def test_conflicts_preserve_evidence_and_are_idempotent(self):
        self.store.import_batch({'vehicles': [{'vin': VIN, 'drivetrain': 'AWD'}]})
        change = {'vehicles': [{'vin': VIN, 'drivetrain': 'FWD'}]}
        self.store.import_batch(change)
        row = self.store.state()['vehicles'][0]
        self.assertEqual(row['drivetrain'], 'AWD')
        self.assertEqual(row['conflicts'][0]['incoming'], 'FWD')
        self.assertEqual(row['review_status'], 'Needs conflict review')
        self.assertEqual(self.store.import_batch(change)['changed'], 0)

    def test_only_configured_critical_fields_are_conflict_protected(self):
        store = service.Store(Path(self.temp.name) / 'critical.sqlite',
                              dict(weights={'a': 1}, critical_fields=['color']))
        try:
            store.import_batch({'vehicles': [{'vin': VIN, 'color': 'black', 'mileage': 100, 'drivetrain': 'AWD'}]})
            store.import_batch({'vehicles': [{'vin': VIN, 'color': 'red', 'mileage': 200, 'drivetrain': 'FWD'}]})
            row = store.state()['vehicles'][0]
            self.assertEqual(row['color'], 'black')
            self.assertEqual(row['conflicts'], [dict(field='color', previous='black', incoming='red')])
            self.assertEqual(row['review_status'], 'Needs conflict review')
            self.assertEqual(row['mileage'], 200)
            self.assertEqual(row['drivetrain'], 'FWD')
        finally:
            store.db.close()

    def test_observation_hash_and_manual_request(self):
        batch = {'observations': [{'vin': VIN, 'asking_price': 24000, 'observed_at': '2026-09-18'}]}
        self.store.import_batch(batch)
        self.store.import_batch(batch)
        self.assertEqual(len(self.store.state()['observations']), 1)
        result = self.store.request({'scope': 'Approved dealer refresh'})
        self.assertEqual(result['status'], 'queued_manual')

    def test_every_table_downloads_as_a_spreadsheet_safe_file(self):
        # The approved plan: every table exports, listing observations and research requests included.
        self.store.import_batch({
            'vehicles': [dict(vin=VIN, asking_price=24000, trim='=HYPERLINK("https://bad.example")', mileage=None, **{'=1+1': 'x'})],
            'dealers': [dict(id='a', name='Caf\u00e9 Autos')], 'evidence': [dict(id='e', vin=VIN, supports=['price'])],
            'observations': [dict(id='first', vin=VIN, asking_price=24500), dict(id='second', vin=VIN, asking_price=24000)]})
        self.store.decision(dict(entity_id=VIN, decision='hold', gate='deeper-checks'))
        self.store.note(dict(entity_id=VIN, note='-2 keys'))
        self.store.request(dict(scope='Find the service records'))
        server = service.ThreadingHTTPServer(('127.0.0.1', 0), service.Handler)
        server.store = self.store
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
        def download(table):
            connection.request('GET', '/api/export?table=' + table)
            response = connection.getresponse()
            return response, response.read()
        try:
            files = {}
            for table in self.store.view()['tables']:
                with self.subTest(table['key']):
                    response, body = download(table['key'])
                    self.assertEqual(response.status, 200)
                    files[table['key']] = list(csv.DictReader(io.StringIO(body.decode('utf-8-sig'))))
                    self.assertEqual(len(files[table['key']]), table['count'])
            self.assertEqual({table: len(rows) for table, rows in files.items()}, dict(
                vehicles=1, dealers=1, evidence=1, observations=2, decisions=1, changes=8, research_requests=1, notes=1))
            self.assertEqual([row['asking_price'] for row in files['observations']], ['24500', '24000'])
            self.assertEqual(files['research_requests'][0]['scope'], 'Find the service records')
            car = files['vehicles'][0]
            self.assertEqual((car['mileage'], car['trim'], car["'=1+1"]), ('', '\'=HYPERLINK("https://bad.example")', 'x'))
            self.assertEqual(files['notes'][0]['note'], "'-2 keys")
            # Excel guesses the wrong alphabet without this mark, and would show the accent as two odd letters.
            self.assertTrue(download('dealers')[1].startswith(b'\xef\xbb\xbf'))
            self.assertEqual(download('nothing')[0].status, 400)
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_http_origin_and_path_guards(self):
        static = Path(self.temp.name) / 'static'
        static.mkdir()
        (static / 'qa-static.json').write_text(json.dumps({'ok': True}))
        server = service.ThreadingHTTPServer(('127.0.0.1', 0), service.Handler)
        server.store = self.store
        server.static_dir = static
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
            connection.request('GET', '/api/state')
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())['vehicles'], [])
            # A static JSON file is already bytes, and must not be JSON-encoded again.
            connection.request('GET', '/qa-static.json')
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), {'ok': True})
            # The approved plan: the page loads nothing from outside, and listing text can never run as page code.
            policy = dict(part.strip().split(' ', 1) for part in response.getheader('Content-Security-Policy').split(';'))
            self.assertEqual(policy['default-src'], "'none'")
            self.assertEqual({policy[kind] for kind in ('script-src', 'style-src', 'img-src', 'connect-src')}, {"'self'"})
            connection.request('GET', '/missing.html')
            response = connection.getresponse()
            self.assertEqual(response.status, 404)
            message = json.loads(response.read())['error']
            self.assertIn('No dashboard is installed', message)
            self.assertIn('/api/state', message)
            self.assertIn('/api/export?table=vehicles', message)
            connection.request('POST', '/api/research-request', json.dumps({'scope': 'refresh'}),
                               {'Content-Type': 'application/json', 'Origin': 'https://external.example'})
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            connection.request('GET', '/../test.sqlite')
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            connection.request('GET', '/api/state', headers={'Host': 'external.example'})
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, content, name='config.json'):
        file = self.dir / name
        file.write_text(content if isinstance(content, str) else json.dumps(content))
        return file

    def test_invalid_config_is_rejected(self):
        good_weights, good_fields = {'a': 1}, ['title']
        bad = {
            'negative weight': dict(weights={'a': -1}, critical_fields=good_fields),
            'zero weight': dict(weights={'a': 0}, critical_fields=good_fields),
            'bool weight': dict(weights={'a': True}, critical_fields=good_fields),
            'string weight': dict(weights={'a': '5'}, critical_fields=good_fields),
            'empty weights': dict(weights={}, critical_fields=good_fields),
            'list weights': dict(weights=[1, 2], critical_fields=good_fields),
            'missing weights': dict(critical_fields=good_fields),
            'string critical_fields': dict(weights=good_weights, critical_fields='title'),
            'object critical_fields': dict(weights=good_weights, critical_fields={'title': True}),
            'empty-string field': dict(weights=good_weights, critical_fields=['title', '']),
            'non-string field': dict(weights=good_weights, critical_fields=['title', 1]),
            'missing critical_fields': dict(weights=good_weights),
            'must-have with no label': dict(weights=good_weights, critical_fields=[], must_haves=[dict(field='awd')]),
            'must-have with a misspelled key': dict(weights=good_weights, critical_fields=[],
                                                    must_haves=[dict(field='awd', label='AWD', fails=['FWD'])]),
            'must-have value outside a list': dict(weights=good_weights, critical_fields=[],
                                                   must_haves=[{'field': 'awd', 'label': 'AWD', 'pass': 'AWD'}]),
            'must-have listed twice': dict(weights=good_weights, critical_fields=[],
                                           must_haves=[dict(field='awd', label='AWD'), dict(field='awd', label='4WD')]),
            'not an object': ['weights'],
        }
        for label, config in bad.items():
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    service.load_config(self.write(config))
                with self.assertRaises(ValueError):
                    service.Store(self.dir / 'never.sqlite', config)
        with self.subTest('not json'):
            with self.assertRaises(ValueError):
                service.load_config(self.write('{not json'))
        with self.subTest('infinite weight'):
            with self.assertRaises(ValueError):
                service.load_config(self.write('{"weights": {"a": Infinity}, "critical_fields": []}'))

    def test_valid_custom_config_loads(self):
        config = dict(weights={'a': 20, 'b': 30.5}, critical_fields=['color'], preferred_powertrain='Hybrid',
                      must_haves=[{'field': 'drivetrain', 'label': 'All-wheel drive', 'pass': ['AWD'], 'fail': ['FWD']}])
        self.assertEqual(service.load_config(self.write(config)), config)
        self.assertEqual(service.load_config(self.write(dict(weights={'a': 1}, critical_fields=[]))),
                         dict(weights={'a': 1}, critical_fields=[]))

    def test_missing_config_falls_back_to_defaults(self):
        config = service.load_config(self.dir / 'absent.json')
        self.assertEqual(config, service.DEFAULT_CONFIG)
        config['weights']['history'] = 1
        config['critical_fields'].append('x')
        self.assertEqual(service.DEFAULT_CONFIG['weights']['history'], 18)
        self.assertNotIn('x', service.DEFAULT_CONFIG['critical_fields'])

    def test_explicit_missing_config_is_an_error(self):
        with self.assertRaises(ValueError):
            service.load_config(self.dir / 'absent.json', required=True)
        database = self.dir / 'never.sqlite'
        result = subprocess.run([sys.executable, str(path), '--config', str(self.dir / 'typo.json'),
                                 '--db', str(database), '--port', '0'],
                                capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('typo.json', result.stderr)
        self.assertFalse(database.exists())

    def test_scores_outside_current_rubric_are_flagged_not_fatal(self):
        database = self.dir / 'shared.sqlite'
        before = service.Store(database)
        before.import_batch({'vehicles': [{'vin': VIN, 'scores': {'history': 15, 'fit': 5}},
                                          {'vin': '2HGCM82633A004353', 'scores': {'history': 10}}]})
        before.db.close()
        after = service.Store(database, dict(weights={'history': 12, 'comfort': 7}, critical_fields=[]))
        try:
            stale, fine = after.state()['vehicles']
            self.assertIsNone(stale['score'])
            self.assertIsNone(stale['score_summary'])
            self.assertIn('fit', stale['score_problem'])
            self.assertEqual(stale['scores'], {'history': 15, 'fit': 5})
            self.assertEqual(fine['score']['earned'], 10)
            self.assertNotIn('score_problem', fine)
        finally:
            after.db.close()

    def test_shipped_config_matches_defaults(self):
        self.assertEqual(service.load_config(path.parent / 'config.json'), service.DEFAULT_CONFIG)
        self.assertEqual(sum(service.DEFAULT_CONFIG['weights'].values()), 100)

    def test_server_exits_on_invalid_config_before_starting(self):
        config = self.write(dict(weights={'a': -1}, critical_fields=[]))
        database = self.dir / 'never.sqlite'
        result = subprocess.run([sys.executable, str(path), '--config', str(config), '--db', str(database), '--port', '0'],
                                capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('weight for a must be a positive number', result.stderr)
        self.assertFalse(database.exists())

class CarsTests(unittest.TestCase):
    """The approved dashboard plan says what the service must work out for each tab. The page only draws it."""
    CONFIG = dict(service.DEFAULT_CONFIG, preferred_powertrain='Hybrid', must_haves=[
        {'field': 'drivetrain', 'label': 'All-wheel drive', 'pass': ['AWD', '4WD'], 'fail': ['FWD', 'RWD']},
        {'field': 'reverse_camera', 'label': 'Reverse camera'}])
    # What a full history check records, each fact backed by one saved source.
    CLEAN = dict(title_status='Clean', structural_damage=False, flood=False, odometer_conflict=False, theft_record=False,
                 vin_matches=True, history_reviewed=True)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.store = self.open()

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def open(self):
        return service.Store(self.dir / 'cars.sqlite', self.CONFIG)

    def save(self, vin=VIN, **fields):
        self.store.import_batch({'vehicles': [dict(vin=vin, **fields)]})

    def save_good(self, vin=VIN, **fields):
        self.save(vin, **{**dict(year=2021, make='Subaru', model='Forester', drivetrain='AWD', reverse_camera=True,
                                 last_confirmed_active_at=hours_ago(2)), **fields})

    def car(self, vin=VIN):
        return next(car for car in self.store.view()['cars'] if car['vin'] == vin)

    def asked(self):
        return [(item['kind'], item['vin']) for item in self.store.view()['queue']]

    def approve(self, vin=VIN, gate='deeper-checks', origin='test'):
        return self.store.decision(dict(entity_id=vin, decision='approve', gate=gate, origin=origin))

    def test_approval_is_refused_until_every_must_have_holds(self):
        cases = {
            'fails a must-have': (dict(drivetrain='FWD'), 'It fails a must-have: All-wheel drive'),
            'a must-have is unknown': (dict(reverse_camera=None), 'Not confirmed yet: Reverse camera'),
            'a count is not a yes': (dict(reverse_camera=1), 'Not confirmed yet: Reverse camera'),
            'an unlisted value is not a pass': (dict(drivetrain='On demand'), 'Not confirmed yet: All-wheel drive'),
            'structural damage': (dict(structural_damage=True), 'structural damage'),
            'salvage title': (dict(title_status='Salvage'), 'title is not clean'),
            'already rejected': (dict(stage='rejected', rejected_reason='Rust'), 'It was rejected: Rust'),
            'listing gone': (dict(status='Unavailable (status unconfirmed)'), 'Its listing is gone'),
            'wrong step': (dict(stage='verified'), "next step is documents, not deeper-checks"),
        }
        for number, (label, (fields, reason)) in enumerate(cases.items()):
            with self.subTest(label):
                vin = f'1HGCM82633A0100{number:02d}'
                self.save_good(vin, **fields)
                with self.assertRaisesRegex(ValueError, reason):
                    self.approve(vin)
                self.assertNotIn(('step', vin), self.asked())
        self.save_good()
        with self.assertRaisesRegex(ValueError, 'origin'):
            self.approve(origin='')
        with self.assertRaisesRegex(ValueError, 'No saved car'):
            self.approve(OTHER_VIN)
        self.assertEqual(self.store.state()['decisions'], [])
        self.assertIn(('step', VIN), self.asked())
        self.approve()
        self.assertEqual([(row['entity_id'], row['decision'], row['gate'], row['origin'])
                          for row in self.store.state()['decisions']], [(VIN, 'approve', 'deeper-checks', 'test')])
        self.assertEqual(self.car()['group'], 'checking')

    def test_a_finalist_needs_a_linked_source_for_every_fact(self):
        self.save_good(stage='verified', **self.CLEAN)
        with self.assertRaisesRegex(ValueError, 'No source is linked for: Clean title'):
            self.approve(gate='documents')
        self.store.import_batch({'evidence': [dict(id='report', vin=VIN, source='History report', supports=[
            'drivetrain', 'reverse_camera', *self.CLEAN])]})
        self.approve(gate='documents')
        self.assertEqual(self.car()['group'], 'finalists')

    def test_settling_a_disagreement_keeps_both_answers_and_unblocks(self):
        listing, sticker = dict(name='Dealer listing'), dict(name='Window sticker')
        self.save_good(fact_source=listing)
        self.save(drivetrain='FWD', fact_source=sticker)
        self.assertEqual(self.asked(), [('conflict', VIN)])
        with self.assertRaisesRegex(ValueError, 'Sources disagree about: All-wheel drive'):
            self.approve()
        pick = dict(entity_id=VIN, field='drivetrain', value='AWD', origin='test')
        with self.assertRaisesRegex(ValueError, 'Pick one of the values'):
            self.store.settle(dict(pick, value='RWD'))
        with self.assertRaisesRegex(ValueError, 'sources changed'):
            self.store.settle(dict(pick, shown=['AWD']))
        self.store.settle(dict(pick, shown=['AWD', 'FWD']))
        saved = self.store.state()['decisions'][0]
        self.assertEqual([(option['value'], option['source']['name']) for option in saved['values']],
                         [('AWD', 'Dealer listing'), ('FWD', 'Window sticker')])
        self.assertEqual((saved['chosen'], saved['origin']), ('AWD', 'test'))
        self.assertIsNotNone(datetime.fromisoformat(saved['timestamp']).tzinfo)
        self.approve()
        self.save(drivetrain='FWD', fact_source=sticker)
        self.assertEqual(self.car()['conflicts'], [], 'the same source repeating itself must not reopen the question')
        self.save(drivetrain='FWD', fact_source=dict(name='Inspection'))
        self.assertEqual(self.asked(), [('conflict', VIN)], 'a new source is new evidence')

    def test_decisions_and_notes_survive_a_restart_and_new_findings(self):
        self.save_good(asking_price=24000)
        self.store.decision(dict(entity_id=VIN, decision='hold', gate='deeper-checks', note='Waiting on a quote', origin='test'))
        self.store.note(dict(entity_id=VIN, note='Ask about the second key', origin='test'))
        self.store.db.close()
        self.store = self.open()
        self.save(asking_price=23000)
        car = self.car()
        self.assertEqual(car['answer']['decision'], 'hold')
        self.assertEqual(car['decisions'][0]['note'], 'Waiting on a quote')
        self.assertEqual([note['note'] for note in car['notes']], ['Ask about the second key'])
        self.assertEqual(self.asked(), [])

    def test_more_evidence_saves_a_request_and_asks_again_only_after_a_finding(self):
        self.save_good()
        saved = self.store.decision(dict(entity_id=VIN, decision='more_evidence', gate='deeper-checks',
                                         note='Find the service records', origin='test'))
        self.assertIn('Find the service records', saved['request']['prompt'])
        self.assertEqual(self.store.state()['research_requests'][0]['status'], 'queued_manual')
        self.assertEqual(self.asked(), [])
        self.save(last_confirmed_active_at=hours_ago(1))
        self.assertEqual(self.asked(), [], 'a routine still-listed check is not the evidence that was asked for')
        self.store.import_batch({'evidence': [dict(id='records', vin=VIN, source='Service records', supports=['service'])]})
        self.assertEqual(self.asked(), [('step', VIN)])

    def test_rechecks_fall_due_at_24_48_and_72_hours(self):
        for stage, hours, due in (('verified', 23, False), ('verified', 25, True), ('discovery', 25, False),
                                  ('discovery', 47, False), ('discovery', 49, True), ('discovery', None, True)):
            with self.subTest(stage=stage, hours=hours):
                self.save_good(stage=stage, last_confirmed_active_at=hours and hours_ago(hours))
                self.assertEqual(self.car()['seen']['due'], due)
                if stage == 'discovery':
                    self.assertEqual(self.asked(), [] if due else [('step', VIN)])
        self.store.import_batch({'dealers': [dict(id='a', inventory_last_checked_at=hours_ago(71)),
                                             dict(id='b', inventory_last_checked_at=hours_ago(73)), dict(id='c')]})
        view = self.store.view()
        self.assertEqual(view['dealers'], dict(total=3, checked=2, due=1))
        self.assertEqual({dealer['id']: dealer['due'] for dealer in view['dealer_rows']}, dict(a=False, b=True, c=False))

    def test_listing_age_is_a_minimum_unless_the_dealer_gives_the_date(self):
        self.save_good()
        self.assertIsNone(self.car()['listing_age'])
        self.store.import_batch({'observations': [dict(vin=VIN, observed_at=hours_ago(24 * 20 + 1)),
                                                  dict(vin=VIN, observed_at=hours_ago(24 * 5 + 1))]})
        age = self.car()['listing_age']
        self.assertEqual((age['days'], age['at_least']), (20, True))
        self.save(listing_date=hours_ago(24 * 30 + 1))
        age = self.car()['listing_age']
        self.assertEqual((age['days'], age['at_least']), (30, False))

    def test_a_vanished_listing_is_set_aside_and_never_called_sold(self):
        self.save_good()
        self.save(status='Unavailable (status unconfirmed)')
        car = self.car()
        self.assertEqual((car['group'], [(tag['text'], tag['note']) for tag in car['tags']]),
                         ('aside', [('Listing gone', 'Not proof it sold')]))
        view = self.store.view()
        self.assertEqual([item['kind'] for item in view['since']['changes']], ['gone', 'new_car'])
        self.assertEqual([view['log'][0][part] for part in ('what', 'after', 'note')],
                         ['Listing gone', 'Status unconfirmed', 'Not proof it sold'])

    def test_the_three_prices_stay_apart_and_a_missing_one_stays_missing(self):
        self.save_good(asking_price=24000, estimated_otd=26100)
        self.save(asking_price=22800)
        prices = self.car()['prices']
        self.assertEqual([prices[kind]['value'] for kind in ('asking', 'estimated', 'written')], [22800, 26100, None])
        self.assertEqual([(change['previous'], change['current']) for change in prices['changes']], [(24000, 22800)])
        self.save(asking_price=0)
        self.assertIsNone(self.car()['prices']['asking']['value'])

    def test_compare_words_every_missing_fact(self):
        # The approved plan: a missing fact reads "Not checked", "Not quoted yet" or "No price listed", never blank, zero or No.
        zeros = dict(asking_price=0, estimated_otd=0, written_otd=0, mileage=0, owners=0, scores=dict(service=None, history=None))
        for known in ({}, zeros):
            with self.subTest(known=known):
                self.save(**known)
                car = self.car()
                missing = {fact['key']: fact['text'] for fact in car['facts'] if fact['missing']}
                self.assertEqual(missing, dict(
                    dict.fromkeys(('estimated', 'score', 'powertrain', 'mileage', 'owners', 'service', 'history', 'condition',
                                   'concern', 'listed', 'seen', 'drive'), 'Not checked'),
                    asking='No price listed', written='Not quoted yet'))
                self.assertEqual({fact['key']: fact['text'] for fact in car['facts'] if not fact['missing']},
                                 dict(must_haves='All-wheel drive, reverse camera not confirmed', stage='Found, waiting for deeper checks'))

    def test_a_call_sheet_lists_what_is_still_open(self):
        # The approved plan: each call sheet carries the car's open facts, so the call can settle them.
        self.save_good(asking_price=24000, mileage=48200, owners=1, fact_source=dict(name='Dealer listing'), **self.CLEAN,
                       scores={key: 1 for key in service.DEFAULT_CONFIG['weights'] if key != 'service'})
        self.save(drivetrain='FWD', fact_source=dict(name='Window sticker'))
        self.assertEqual(self.car()['open_facts'], [
            'All-wheel drive: Dealer listing says AWD, Window sticker says FWD',
            'Independent inspection allowed: not checked', 'Service records: not checked'])

    def test_every_dealer_stays_listed_with_matches_counted_from_the_cars(self):
        # The approved plan: every dealer checked is shown, one with no match included, and no count is typed in.
        checked = dict(inventory_last_checked_at=hours_ago(1), matches=9)
        self.store.import_batch({'dealers': [dict(id='none', name='No match', drive_time_minutes=5, **checked),
                                             dict(id='two', name='Two cars', drive_time_minutes=50, **checked),
                                             dict(id='new', name='Never checked', drive_time_minutes=1)]})
        self.save_good(dealer_id='two')
        self.save_good(OTHER_VIN, dealer_id='two', stage='rejected')
        def listed():
            return [(dealer['name'], dealer['matches'], dealer['aside']) for dealer in self.store.view()['dealer_rows']]
        self.assertEqual(listed(), [('Two cars', 2, 1), ('No match', 0, 0), ('Never checked', None, 0)])
        self.save(OTHER_VIN, dealer_id='none')
        self.assertEqual(listed(), [('No match', 1, 1), ('Two cars', 1, 0), ('Never checked', None, 0)])

    def test_the_change_log_gives_before_after_and_source_newest_first(self):
        # The approved plan: Changes reads the service's own log, newest first, and holds no typed-in rows.
        self.assertEqual(self.store.view()['log'], [])
        listing, sticker = (dict(name=name, url=f'https://dealer.example/{page}')
                            for name, page in (('Dealer listing', 'car'), ('Window sticker', 'sticker')))
        steps = (
            lambda: self.save_good(asking_price=24000, mileage=48200, stage='discovery', fact_source=listing),
            lambda: self.save(asking_price=22800, fact_source=listing),
            lambda: self.save(drivetrain='FWD', fact_source=sticker),
            lambda: self.store.settle(dict(entity_id=VIN, field='drivetrain', value='AWD', origin='chat')),
            lambda: self.store.decision(dict(entity_id=VIN, decision='hold', gate='deeper-checks', origin='chat')),
            lambda: self.store.decision(dict(entity_id=VIN, decision='reject', gate='deeper-checks', origin='chat')),
            lambda: self.store.note(dict(entity_id=VIN, note='Ask about the second key')),
            lambda: self.save(stage='verified', fact_source=dict(name='History report')),
            lambda: self.store.request(dict(scope='Find the service records')))
        for index, step in enumerate(steps):
            self.store.clock = lambda stamp=hours_ago(20 - index): stamp
            step()
        log = self.store.view()['log']
        self.assertEqual([(row['what'], row['before'], row['after'], [source['name'] for source in row['sources']]) for row in log], [
            ('Research request saved', 'Not on record', 'Find the service records', ['Saved request']),
            ('Stage changed', 'Found', 'History check done', ['History report']),
            ('Note added', 'Not on record', 'Ask about the second key', ['Your note']),
            ('You rejected a car', 'On hold', 'Rejected', ['Your decision, from chat']),
            ('You put a car on hold', 'No answer yet', 'On hold', ['Your decision, from chat']),
            ('You settled a disagreement', 'AWD (Dealer listing), FWD (Window sticker)', 'AWD', ['Your decision, from chat']),
            ('Sources disagree', 'AWD, Dealer listing', 'FWD, Window sticker', ['Window sticker']),
            ('Price cut', '$24,000', '$22,800', ['Dealer listing']),
            ('New car', 'Not on record', '$24,000, 48,200 miles', ['Dealer listing'])])
        self.assertEqual([row['sources'][0]['url'] for row in log[-2:]], ['https://dealer.example/car'] * 2)
        self.assertEqual([row['ago'] for row in log[:1] + log[-1:]], ['12 hours ago', '20 hours ago'])

    def test_a_change_names_only_evidence_saved_with_it(self):
        # An older report cannot be where a newer value came from, so the log must not credit it.
        self.store.clock = lambda stamp=hours_ago(30): stamp
        self.store.import_batch({'vehicles': [dict(vin=VIN, title_status='Clean')],
                                 'evidence': [dict(id='old', vin=VIN, source='History report', supports=['title', 'mileage'])]})
        self.store.clock = lambda stamp=hours_ago(3): stamp
        self.save(mileage=48200)
        self.store.clock = lambda stamp=hours_ago(2): stamp
        self.store.import_batch({'vehicles': [dict(vin=VIN, owners=1)],
                                 'evidence': [dict(id='new', vin=VIN, source='Registration', supports=['owners'])]})
        named = {row['what']: [source['name'] for source in row['sources']] for row in self.store.view()['log']}
        self.assertEqual((named['Mileage added'], named['Owners added']), ([], ['Registration']))

    def test_changes_are_counted_from_the_last_visit(self):
        for hours, price in ((24 * 9, 24000), (50, 23000), (3, 22000)):
            self.store.clock = lambda stamp=hours_ago(hours): stamp
            self.save_good(asking_price=price)
        def found(since):
            return [item['text'] for item in self.store.view(since)['since']['changes']]
        self.assertEqual(found(hours_ago(10)), ['$23,000 to $22,000'])
        self.assertEqual(found(None), ['$23,000 to $22,000', '$24,000 to $23,000'], 'a first visit looks back seven days')

    def test_preferred_powertrain_comes_first_then_points_earned(self):
        for number, (power, points) in enumerate((('Gas', 18), ('Hybrid', 9), ('Hybrid', 15), ('Gas', None))):
            self.save_good(f'1HGCM82633A0200{number:02d}', powertrain=power, scores=dict(history=points))
        self.assertEqual([(car['powertrain'], car['score']['earned']) for car in self.store.view()['cars']],
                         [('Hybrid', 15), ('Hybrid', 9), ('Gas', 18), ('Gas', 0)])

    def test_empty_screens_say_why(self):
        self.assertIn('No research has been saved yet', self.store.view()['empty'])
        self.store.import_batch({'dealers': [dict(id='a'), dict(id='b')]})
        self.assertIn('none has been checked', self.store.view()['empty'])
        self.store.import_batch({'dealers': [dict(id='a', inventory_last_checked_at=hours_ago(1))]})
        self.assertIn('1 of 2 dealers have been checked', self.store.view()['empty'])
        self.save_good(reverse_camera=None)
        view = self.store.view()
        self.assertIsNone(view['empty'])
        self.assertIn("1 car needs a recheck or a missing fact first", view['queue_empty'])

    def test_no_car_can_be_approved_before_must_haves_are_set_up(self):
        store = service.Store(self.dir / 'fresh.sqlite')
        self.addCleanup(store.db.close)
        store.import_batch({'vehicles': [dict(vin=VIN, last_confirmed_active_at=hours_ago(1))]})
        with self.assertRaisesRegex(ValueError, 'must-haves are not set up'):
            store.decision(dict(entity_id=VIN, decision='approve', gate='deeper-checks', origin='test'))
        self.assertIn('must-haves are not set up', store.view()['queue_empty'])

    def test_listing_links_can_only_open_web_pages_and_phone_numbers(self):
        for url in ('javascript:alert(1)', 'data:text/html,hi', 'file:///etc/hosts', ' https://dealer.example', 7):
            with self.subTest(url=url):
                self.save_good(listing_url=url, carfax_url=url, dealer_id='a')
                self.store.import_batch({'dealers': [dict(id='a', phone='javascript:alert(1)', phone_source_url=url)],
                                         'evidence': [dict(id='e', vin=VIN, source='Listing', source_url=url)]})
                car = self.car()
                self.assertEqual([car['listing_url'], car['history_url'], car['sources'][0]['url'], car['dealer']['phone_url'],
                                  car['dealer']['phone_source']], [None] * 5)
        self.save_good(listing_url='https://dealer.example/car')
        self.store.import_batch({'dealers': [dict(id='a', phone='(202) 555-0143')]})
        car = self.car()
        self.assertEqual((car['listing_url'], car['dealer']['phone_url']), ('https://dealer.example/car', 'tel:+12025550143'))

    def test_one_badly_shaped_record_does_not_blank_the_screen(self):
        # Shapes an agent's import has room to get wrong, since the service checks only the VIN and the scores.
        self.save(OTHER_VIN, questions='Is there a second key?', score_reasons=['Clean'], powertrain=['Hybrid'],
                  dealer_id=['a'], confidence={}, stage=['verified'], negotiation_evidence='none', asking_price='24,000')
        self.save_good()
        cars = {car['vin']: car for car in self.store.view()['cars']}
        self.assertEqual(set(cars), {VIN, OTHER_VIN})
        self.assertEqual(cars[OTHER_VIN]['questions'], ['Is there a second key?'])
        self.assertIsNone(cars[OTHER_VIN]['prices']['asking']['value'])

    def test_a_saved_report_opens_by_evidence_id_from_its_folder_only(self):
        folder = self.dir / 'my-search'
        (folder / 'reports').mkdir(parents=True)
        (folder / 'reports' / 'history.pdf').write_bytes(b'%PDF-1.7 report')
        (folder / 'page.pdf').write_bytes(b'<script>alert(1)</script>')
        (folder / 'notes.txt').write_bytes(b'private')
        (self.dir / 'outside.pdf').write_bytes(b'%PDF-1.7 outside')
        files = dict(good='my-search/reports/history.pdf', up='../outside.pdf', full=str(self.dir / 'outside.pdf'),
                     web='page.pdf', text='notes.txt', gone='reports/none.pdf', none=None)
        self.store.import_batch({'evidence': [dict(id=key, vin=VIN, file=name) for key, name in files.items()]})
        self.assertEqual(self.store.report('good', folder), ('application/pdf', b'%PDF-1.7 report'))
        for key in ['up', 'full', 'web', 'text', 'gone', 'none', 'reports/history.pdf']:
            with self.subTest(key):
                self.assertIsNone(self.store.report(key, folder))

class DemoTests(unittest.TestCase):
    """The approved dashboard plan: one command shows an invented search and never touches a real one."""

    def test_the_demo_never_touches_the_real_search(self):
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / 'used-car-search'
            root = path.parents[1]
            ignored = shutil.ignore_patterns('__pycache__', '*.sqlite*')
            for name in ('service', 'dashboard'):
                shutil.copytree(root / name, copy / name, ignore=ignored)
            for real in (None, b'the real search'):
                with self.subTest(database_already_there=bool(real)):
                    if real:
                        (copy / 'service' / 'search.sqlite').write_bytes(real)
                    before = self.files(copy)
                    view = self.run_demo(copy)
                    self.assertEqual((len(view['cars']), view['dealers']['total'], bool(view['demo'])), (7, 6, True))
                    self.assertEqual(self.files(copy), before)

    def files(self, folder):
        return {str(file.relative_to(folder)): file.read_bytes() for file in folder.rglob('*') if file.is_file()}

    def run_demo(self, copy):
        demo = subprocess.Popen([sys.executable, '-B', str(copy / 'service' / 'server.py'), '--demo', '--port', '0'],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            connection = http.client.HTTPConnection(urlparse(re.search(r'http://\S+', demo.stdout.readline())[0]).netloc, timeout=30)
            connection.request('GET', '/api/view')
            view = json.loads(connection.getresponse().read())
            connection.request('POST', '/api/note', json.dumps(dict(entity_id=view['cars'][0]['vin'], note='A demo note')),
                               {'Content-Type': 'application/json'})
            self.assertEqual(connection.getresponse().status, 200)
            connection.close()
            return view
        finally:
            demo.terminate()
            demo.wait(timeout=30)
            demo.stdout.close()

    def test_the_demo_refuses_a_real_database_or_config(self):
        with tempfile.TemporaryDirectory() as temp:
            for option in ('--db', '--config'):
                with self.subTest(option):
                    target = Path(temp) / 'real'
                    result = subprocess.run([sys.executable, str(path), '--demo', option, str(target), '--port', '0'],
                                            capture_output=True, text=True, timeout=30)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('--demo shows an invented search and never opens a real one', result.stderr)
                    self.assertFalse(target.exists())

    def test_the_demo_shows_every_situation_the_plan_names(self):
        store = service.load_demo(path.parent / 'demo.json')
        self.addCleanup(store.db.close)
        view = store.view()
        cars = view['cars']
        tags = [tag['text'] for car in cars for tag in car['tags']]
        self.assertEqual({text: tags.count(text) for text in ('Rejected', 'Listing gone', 'Sources disagree', 'Recheck due')},
                         {'Rejected': 1, 'Listing gone': 1, 'Sources disagree': 1, 'Recheck due': 1})
        self.assertEqual(sum(bool(car['prices']['changes']) for car in cars), 1)
        self.assertEqual(sum(car['prices']['asking']['value'] is None for car in cars), 1)
        self.assertEqual({item['kind'] for item in view['queue']}, {'conflict', 'step'})
        self.assertEqual([len(car['questions']) for car in cars], [3] * 7, 'every call sheet carries three questions')
        dealers = view['dealer_rows']
        self.assertEqual((len(dealers), sum(dealer['matches'] == 0 for dealer in dealers), sum(dealer['due'] for dealer in dealers)), (6, 2, 1))
        self.assertEqual([row['what'] for row in view['log'] if not row['sources'] and not row['routine']], [],
                         'every change in the demo must name its source')
        unlinked = [(car['name'], category['label']) for car in cars for category in car['categories']
                    if category['points'] is not None and not category['evidence']]
        self.assertEqual(unlinked, [], 'every score in the demo must link to its evidence')

    def test_nothing_in_the_demo_can_point_at_a_real_car_or_dealer(self):
        text = (path.parent / 'demo.json').read_text(encoding='utf-8')
        rows = [row for batch in json.loads(text)['batches'] for table in batch['import'].values() for row in table]
        # Position 9 of a real North American VIN is a digit or X, so an N there matches no car.
        self.assertEqual({row['vin'][8] for row in rows if 'vin' in row}, {'N'})
        self.assertEqual({urlparse(url).hostname.rsplit('.', 1)[1] for url in re.findall(r'https?://[^"\s]+', text)}, {'example'})
        phones = [row['phone'] for row in rows if row.get('phone')]
        self.assertTrue(phones)
        for phone in phones:
            self.assertRegex(phone, r'^\(\d{3}\) 555-01\d\d$', 'numbers set aside for fiction')

class PublicDemoTests(unittest.TestCase):
    """The public demo page uses a saved copy produced by the service and must never publish template copies."""

    def test_saved_demo_view_matches_the_service(self):
        saved_path = path.parent / 'demo-view.json'
        saved = json.loads(saved_path.read_text(encoding='utf-8'))
        rebuilt = service.demo_view(path.parent / 'demo.json', at=datetime.fromisoformat(saved['now']))
        self.assertEqual(saved, rebuilt)
        self.assertEqual((len(saved['cars']), saved['dealers']['total'], bool(saved['demo'])), (7, 6, True))

    def test_write_demo_view_refuses_real_search_flags(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'demo-view.json'
            for extra in (['--demo'], ['--db', str(Path(temp) / 'real.sqlite')],
                          ['--config', str(Path(temp) / 'real.json')]):
                with self.subTest(extra=extra):
                    result = subprocess.run([sys.executable, str(path), '--write-demo-view', str(target), *extra],
                                            capture_output=True, text=True, timeout=30)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('--write-demo-view uses only service/demo.json', result.stderr)
                    self.assertFalse(target.exists())

    def test_pages_workflow_skips_template_copies_and_ships_no_brief(self):
        workflow = (path.parents[1] / '.github' / 'workflows' / 'pages.yml').read_text(encoding='utf-8')
        guard = "if: github.repository == 'korabeland/used-car-search'"
        self.assertEqual(workflow.count(guard), 2, 'both build and deploy jobs must skip template copies')
        self.assertNotIn('search-brief.md', workflow)
        self.assertNotIn('my-search', workflow)
        self.assertIn('service/demo-view.json', workflow)

if __name__ == '__main__':
    unittest.main()
