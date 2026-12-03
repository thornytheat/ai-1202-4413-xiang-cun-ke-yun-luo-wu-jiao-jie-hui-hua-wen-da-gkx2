from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest

from ruralhandoff.desk import HandoffDesk
from ruralhandoff.fixtures import follow_changes, load_scenario, load_settings, stage_initial
from ruralhandoff.server import ROOT_ROUTE, Service


@contextmanager
def running(desk):
    with Service(('127.0.0.1', 0), desk, 'terminal-operator', {'staff':'staff-roster-demo'}) as service:
        thread = Thread(target=service.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:' + str(service.server_port)
        finally:
            service.shutdown()
            thread.join(timeout=2)


def ask(site, route, body=None, token=None):
    headers = {'Content-Type':'application/json'}
    if token is not None:
        headers['Authorization'] = 'Bearer ' + token
    request = Request(site+route, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urlopen(request, timeout=5) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


class TestBusinessEntry(unittest.TestCase):
    def setUp(self):
        self.sample = load_scenario()
        self.modified = load_scenario(True)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = self.sample['query']['at']
        self.desk = HandoffDesk(Path(temp.name)/'live.sqlite3', load_settings(), lambda: self.now)
        self.assertTrue(stage_initial(self.desk, self.sample))

    def test_http_normal_and_dirty_version_lifecycle(self):
        with running(self.desk) as site:
            self.assertEqual(ask(site,'/healthz')[1]['status'],'ok')
            self.assertIn(f'POST {ROOT_ROUTE}',ask(site,'/routes')[1]['routes'])
            status, ordinary = ask(site, ROOT_ROUTE, self.sample['query'])
            self.assertEqual(status,200)
            self.assertEqual(ordinary['outcome'],'cited')
            self.assertGreater(len(ordinary['handoff_quotes']),0)
            self.assertEqual(ask(site,'/api/admin/editions')[0],401)
            self.assertEqual(ask(site,'/api/admin/editions',token='terminal-operator')[0],200)
            report = follow_changes(self.desk, self.modified)
            self.assertGreaterEqual(sum(len(report[role]['rejected']) for role in ('feed','observations','lexicon')), 7)
            self.now = self.modified['query']['at']
            modified_status, modified = ask(site, ROOT_ROUTE, self.modified['query'])
            self.assertEqual(modified_status,200)
            self.assertEqual(modified['binding']['query_editions']['catalog']['generation'],2)
            self.assertNotEqual(ordinary['binding']['retrieval_key'], modified['binding']['retrieval_key'])
            self.assertEqual(ask(site, ROOT_ROUTE+'/receipt?request_id=first-look')[0],409)
            self.assertEqual(ask(site, ROOT_ROUTE+'/receipt?request_id=after-feed')[1],modified)

    def test_cli_walkthrough_runs_the_same_path(self):
        command = [sys.executable,'-m','ruralhandoff','demo','--dirty']
        env = os.environ | {'PYTHONPATH': str(Path(__file__).resolve().parents[1]/'src')}
        proc = subprocess.run(command, capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(proc.returncode,0,proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data['initial']['outcome'],'cited')
        self.assertEqual(data['current']['binding']['query_editions']['observations']['generation'], 2)

    def test_simultaneous_retries_return_a_single_receipt(self):
        with running(self.desk) as site, ThreadPoolExecutor(max_workers=3) as pool:
            replies = list(pool.map(lambda work: ask(site, ROOT_ROUTE,self.sample['query']), range(3)))
        self.assertEqual(replies[0],replies[-1])
        self.assertTrue(all(status == 200 for status, _ in replies))
        with self.desk.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute('SELECT COUNT(*) FROM receipts').fetchone()[0],1)

    def test_rollback_must_not_resurrect_suspended_result(self):
        # TRAP-35
        follow_changes(self.desk, self.modified)
        self.now = self.modified['query']['at'] + 1
        self.desk.manage('restore', {'target_generation':1,'expected_generation':2,'effective_at': self.now})
        suspend = [{'kind':'suspend','selector':'category','subject':item['category'],
                    'opens':self.now,'closes':self.now+100,'reason':'site_suspended'}
                   for item in self.sample['catalog']['changes']]
        self.desk.manage('restrictions', {'expected_generation':2,'effective_at':self.now,'rules':suspend})
        result = self.desk.search(self.modified['query'] | {'request_id':'after-restore','at':self.now},'reader')
        self.assertEqual(result['binding']['query_editions']['catalog']['generation'],3)
        self.assertEqual(result['retrieval']['fallback'],'all_candidates_filtered')
        self.assertEqual(result['handoff_quotes'],[])


from ruralhandoff.storage import Problem


class TestBoundEvidence(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.normal = load_scenario()
        self.start = self.normal['query']['at']
        self.now = self.start
        self.app = HandoffDesk(Path(workspace.name)/'citations.sqlite3',load_settings(),lambda:self.now)
        stage_initial(self.app,self.normal)

    def portions(self, reply):
        return {citation['identifier'] for citation in reply['details'].get('citations',[])}

    def test_private_clause_only_contributes_to_authorised_search(self):
        open_result = self.app.search(self.normal['query'],'reader')
        staff_result = self.app.search(self.normal['query'],'staff')
        private_id = self.normal['catalog']['changes'][1]['identifier']
        self.assertNotIn(private_id,self.portions(open_result))
        self.assertIn(private_id,self.portions(staff_result))
        denied = self.app.search(self.normal['query'] | {'request_id':'no-text','text':'qzzzz'},'reader')
        self.assertEqual(denied['handoff_quotes'],[])

    def test_policy_time_boundary_expires_same_version_receipt(self):
        grant = self.normal['policy']['rules'][0] | {'closes':self.start+10}
        self.app.manage('restrictions',{'expected_generation':1,'effective_at':self.start,'rules':[grant]})
        answer = self.app.search(self.normal['query'],'staff')
        private_ref = self.normal['catalog']['changes'][1]['identifier']
        self.assertIn(private_ref,self.portions(answer))
        self.now += 10
        with self.assertRaises(Problem) as stale:
            self.app.receipt('staff',self.normal['query']['request_id'])
        self.assertEqual(stale.exception.code,'eligibility_changed')
        historic = self.app.search(self.normal['query'] | {'request_id':'history-read'},'staff')
        self.assertNotIn(private_ref,self.portions(historic))

    def test_policy_release_rechecks_followup_before_reusing_context(self):
        start = self.app.search(self.normal['query'],'staff')
        self.now += 11
        self.app.manage('restrictions',{'expected_generation':1,'effective_at':self.now,'rules':[]})
        next_turn = self.normal['query'] | {'request_id':'followup','from_request':start['request_id'],
                                            'text':'那个', 'at':self.now}
        with self.assertRaises(Problem) as removed:
            self.app.search(next_turn,'staff')
        self.assertEqual(removed.exception.code,'edition_changed')


class TestCrossOriginReview(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = load_scenario()
        self.start = self.data['query']['at']
        self.now = self.start
        self.desk = HandoffDesk(Path(folder.name)/'review.sqlite3', load_settings(), lambda: self.now)
        stage_initial(self.desk, self.data)
        self.target = self.data['catalog']['changes'][0]['identifier']
        self.settings = load_settings()

    def _rows(self, registered_value, remote_value, generation, offset=0):
        base = self.start + offset
        return {'expected_generation': generation, 'effective_at': base,
                'rows': [
                    {'identifier': self.target, 'field': 'validated_hours', 'sampled': base - 40,
                     'received': base - 35, 'schema': 2, 'unit': 'h',
                     'value': registered_value, 'origin': 'registered'},
                    {'identifier': self.target, 'field': 'validated_hours', 'sampled': base - 10,
                     'received': base - 5, 'schema': 2, 'unit': 'h',
                     'value': remote_value, 'origin': 'remote-station'},
                ]}

    def _ask(self, request_id):
        return self.desk.search(self.data['query'] | {'request_id': request_id, 'at': self.now}, 'reader')

    def test_dispute_warns_then_aligned_readings_retire_the_warning(self):
        disagreement = self.settings['measurement_tolerance'] + 10
        self.now = self.start + 200
        self.desk.manage('observations', self._rows(12.0, 12.0 + disagreement, 1))
        warned = self._ask('disputed-look')
        summary = warned['details']['signal_summary']
        self.assertIn(self.target, summary['pending_review'])
        quote = next(item for item in warned['handoff_quotes'] if item['identifier'] == self.target)
        self.assertFalse(quote['desk_guidance']['actionable'])
        self.assertEqual(quote['desk_guidance']['review_state'], 'cross_origin_review')
        origins = {reading['origin']: reading for reading in quote['desk_guidance']['origin_readings']}
        self.assertEqual({origins['registered']['sampled'], origins['remote-station']['sampled']},
                         {self.start - 40, self.start - 10})
        self.assertEqual(origins['registered']['value'], 12.0)
        self.assertEqual(origins['remote-station']['value'], 12.0 + disagreement)
        # 仍有其它可照办规程时整体状态保持 cited，但争议条目标注为仅供参考。
        self.assertEqual(quote['reason'], 'handoff_rule_reference_only')

        # 双方新读数落到容许差内，撤下警示。
        self.now += 200
        self.desk.manage('observations', self._rows(14.0, 15.0, 2, offset=200))
        cleared = self._ask('reconciled-look')
        cleared_summary = cleared['details']['signal_summary']
        self.assertNotIn(self.target, cleared_summary['pending_review'])
        cleared_quote = next(item for item in cleared['handoff_quotes'] if item['identifier'] == self.target)
        self.assertTrue(cleared_quote['desk_guidance']['actionable'])
        self.assertEqual(cleared_quote['desk_guidance']['tier'], 'measured')

    def test_route_with_only_disputed_clauses_answers_reference_only(self):
        disagreement = self.settings['measurement_tolerance'] + 10
        self.now = self.start + 200
        # 新班线只有一条规程，制造"只剩争议条文可查"的场景。
        template = self.data['catalog']['changes'][0]
        sole = {k: v for k, v in template.items()
                if k in ('operation', 'title', 'detail', 'source', 'category', 'partner',
                         'tags', 'audience', 'closes', 'capacity', 'handoff_level',
                         'fallback', 'quality', 'flags')}
        sole.update({'identifier': 'handoff-sole', 'sequence': 2, 'district': '争议专区',
                     'opens': self.start - 100})
        self.desk.manage('stage', {'draft': 'sole-route', 'expected_generation': 1, 'changes': [sole]})
        self.desk.manage('publish', {'draft': 'sole-route', 'effective_at': self.start})
        rows = self._rows(12.0, 12.0 + disagreement, 1)
        for row in rows['rows']:
            row['identifier'] = 'handoff-sole'
        self.desk.manage('observations', rows)
        answer = self.desk.search(
            self.data['query'] | {'request_id': 'only-disputed', 'at': self.now,
                                  'district': '争议专区'}, 'reader')
        self.assertEqual([item['identifier'] for item in answer['handoff_quotes']], ['handoff-sole'])
        self.assertTrue(all(not item['desk_guidance']['actionable'] for item in answer['handoff_quotes']))
        self.assertEqual(answer['outcome'], 'cited_reference')
        self.assertEqual(answer['details']['actionable_identifiers'], [])
        self.assertEqual(answer['details']['reference_only_identifiers'], ['handoff-sole'])
