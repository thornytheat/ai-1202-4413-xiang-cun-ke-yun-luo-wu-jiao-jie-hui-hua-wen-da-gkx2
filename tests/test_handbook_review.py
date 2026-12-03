from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ruralhandoff.fixtures import load_scenario, load_settings
from ruralhandoff.storage import HandoffLedger
from ruralhandoff.route_handbooks.contracts import RouteHandbooksEntry
from ruralhandoff.handbook_review.contracts import (
    PENDING_REVIEW_REASON,
    TIER_BASELINE,
    TIER_MEASURED,
    TIER_PENDING_REVIEW,
    HandbookReviewFeature,
    HandbookReviewObservation,
    OriginSnapshot,
)
from ruralhandoff.handbook_review.history import freshness, select, selection_counts
from ruralhandoff.handbook_review.service import HandbookReviewObservations


TIER_ORDER = {TIER_MEASURED: 0, TIER_PENDING_REVIEW: 1, TIER_BASELINE: 2}


def observation(identifier, sampled, received, value, origin, schema=2, unit='h'):
    return {'identifier': identifier, 'field': 'validated_hours', 'sampled': sampled,
            'received': received, 'schema': schema, 'unit': unit, 'value': value, 'origin': origin}


class TestSignal(unittest.TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.ledger = HandoffLedger(Path(self.root.name)/'features.sqlite3')
        self.settings = load_settings()
        self.features = HandbookReviewObservations(self.settings)
        scenario = load_scenario()
        self.feature_input = scenario['observations']
        self.clock = scenario['query']['at']
        self.entries = tuple(RouteHandbooksEntry.read(row) for row in scenario['catalog']['changes'])

    def load(self, rows=None, generation=0):
        data = self.feature_input if rows is None else self.feature_input | {'rows': rows, 'expected_generation': generation}
        with self.ledger.transaction(writing=True) as tx:
            return self.features.append(tx, data)

    def resolve(self, time=None):
        with self.ledger.transaction() as tx:
            return self.features.at(tx, self.entries, self.clock if time is None else time)

    def test_observation_kilounit_calibrates_at_legacy_schema(self):
        first = self.load()
        _, value = self.resolve()
        expected = self.feature_input['rows'][1]['value'] * self.settings['legacy_factor']
        legacy = value[self.entries[1].clause_ref]
        self.assertAlmostEqual(legacy.value, expected, places=5)
        self.assertIsNone(legacy.reason)
        self.assertEqual(first['stored'], 4)

    def test_future_and_late_arrival_never_enter_early_decision(self):
        # TRAP-42
        row = self.feature_input['rows'][0]
        new = dict(row, sampled=self.clock-30, received=self.clock+30, value=row['value']+500)
        future = dict(row, sampled=self.clock+5, received=self.clock+10, value=row['value']+600)
        self.load([row, new, future])
        identifier = self.entries[0].clause_ref
        self.assertAlmostEqual(self.resolve()[1][identifier].value, row['value'])
        self.assertNotEqual(self.resolve(self.clock+31)[1][identifier].value,row['value'])

    def test_outside_ttl_uses_catalog_baseline(self):
        self.load()
        latest = self.feature_input['rows'][0]['sampled']
        feature = self.resolve(latest+self.settings['feature_ttl'])[1][self.entries[0].clause_ref]
        self.assertEqual(feature.reason, 'expired_observation')
        self.assertEqual(feature.value, self.entries[0].default_review_hours)

    def test_unsupported_schema_is_explicit(self):
        other_version = dict(self.feature_input['rows'][0], schema=9)
        self.load([other_version])
        _, values = self.resolve()
        self.assertEqual(values[self.entries[0].clause_ref].reason, 'incompatible_schema')
        self.assertEqual(values[self.entries[1].clause_ref].reason, 'no_observation_as_of')

    def test_conflicts_are_retired_instead_of_overwriting(self):
        first = self.feature_input['rows'][0]
        stamped = self.load([first, dict(first, value=0 if first['value'] else 1)])
        self.assertEqual(stamped['stored'], 0)
        self.assertEqual([row['reason'] for row in stamped['rejected']], ['conflicting_observation']*2)

    def test_duplicate_observation_is_stored_once(self):
        repeated = self.feature_input['rows'][1]
        result = self.load([repeated, repeated])
        self.assertEqual(result['stored'], 1)
        self.assertFalse(result['rejected'])

    def test_origin_disagreement_marks_pending_review_with_both_timestamps(self):
        # 登记点报正常、别站刚报超限：列出两边观测时间并进入待复核。
        target = self.entries[0]
        rows = [
            observation(target.clause_ref, self.clock - 40, self.clock - 35, 12.0, 'registered'),
            observation(target.clause_ref, self.clock - 10, self.clock - 5, 20.0, 'remote-station'),
        ]
        feature = select([HandbookReviewObservation.read(row) for row in rows], self.clock,
                         target.default_review_hours, self.settings)
        self.assertEqual(feature.review_state, PENDING_REVIEW_REASON)
        self.assertFalse(feature.actionable)
        self.assertEqual(feature.tier, 'pending_review')
        origins = {snapshot.origin: snapshot for snapshot in feature.snapshots}
        self.assertEqual(set(origins), {'registered', 'remote-station'})
        self.assertEqual(origins['registered'].sampled, self.clock - 40)
        self.assertEqual(origins['remote-station'].sampled, self.clock - 10)
        self.assertGreater(origins['remote-station'].value - origins['registered'].value,
                           self.settings['measurement_tolerance'])

    def test_aligned_new_readings_clear_the_warning(self):
        # 双方新读数落在容许差内即可撤下警示，恢复为可照办的实测规程。
        target = self.entries[0]
        disputed = [
            observation(target.clause_ref, self.clock - 40, self.clock - 35, 12.0, 'registered'),
            observation(target.clause_ref, self.clock - 30, self.clock - 25, 20.0, 'remote-station'),
        ]
        reviewed = select([HandbookReviewObservation.read(row) for row in disputed], self.clock,
                          target.default_review_hours, self.settings)
        self.assertEqual(reviewed.review_state, PENDING_REVIEW_REASON)
        reconciled = disputed + [
            observation(target.clause_ref, self.clock - 4, self.clock - 2, 13.0, 'registered'),
            observation(target.clause_ref, self.clock - 3, self.clock - 1, 14.0, 'remote-station'),
        ]
        cleared = select([HandbookReviewObservation.read(row) for row in reconciled], self.clock,
                         target.default_review_hours, self.settings)
        self.assertIsNone(cleared.review_state)
        self.assertTrue(cleared.actionable)
        self.assertEqual(cleared.tier, 'measured')
        self.assertEqual(len(cleared.snapshots), 2)

    def test_baseline_interval_never_outranks_a_measured_feature(self):
        # 默认间隔（兜底）即使数值更小，也不能把条文顶到实测正常的规程前。
        measured = HandbookReviewFeature(40.0, 'registered_origin', 5, None)
        expired = HandbookReviewFeature(36.0, 'baseline', None, 'expired_observation')
        pending = HandbookReviewFeature(38.0, 'cross_origin_review', 2,
                                        PENDING_REVIEW_REASON, (), PENDING_REVIEW_REASON,
                                        (OriginSnapshot('registered', 1, 2, 38.0),))
        ranked = sorted((measured, expired, pending),
                        key=lambda feature: (TIER_ORDER[feature.tier], feature.value))
        self.assertEqual([feature.tier for feature in ranked],
                         ['measured', 'pending_review', 'baseline'])

    def test_summary_exposes_pending_review_and_actionable_lists(self):
        target = self.entries[0].clause_ref
        signals = {
            target: HandbookReviewFeature(12.0, 'cross_origin_review', 4, PENDING_REVIEW_REASON,
                                          (), PENDING_REVIEW_REASON,
                                          (OriginSnapshot('registered', 1, 2, 12.0),
                                           OriginSnapshot('remote-station', 3, 4, 20.0))),
            self.entries[1].clause_ref: HandbookReviewFeature(4.0, 'registered_origin', 2, None),
            self.entries[2].clause_ref: HandbookReviewFeature(36.0, 'baseline', None, 'expired_observation'),
        }
        summary = selection_counts(signals)
        self.assertEqual(summary['pending_review'], [target])
        self.assertEqual(summary['actionable_clauses'], [self.entries[1].clause_ref])
        self.assertIn(target, summary['manual_needs_check'])
        self.assertEqual(summary['pending_review_origin_readings'][target][0]['origin'], 'registered')
        buckets = freshness(signals, self.settings['feature_ttl'])
        self.assertEqual(buckets['pending_review'], [target])
        self.assertEqual(buckets['baseline_only'], [self.entries[2].clause_ref])

    def test_late_backfilled_observation_never_changes_the_original_as_of_decision(self):
        # 迟到观测即使在查单之后才送达，按原时点重查仍只看到当时的读数。
        target = self.entries[0].clause_ref
        early_rows = [observation(target, self.clock - 60, self.clock - 55, 12.0, 'registered')]
        self.load(early_rows)
        _, first_signals = self.resolve()
        self.assertEqual(first_signals[target].value, 12.0)
        late = observation(target, self.clock - 2, self.clock + 20, 99.0, 'registered')
        self.load(early_rows + [late], generation=1)
        # 原时点重查：迟到记录尚未交付，引文与读数保持原样（新版在该时点尚不可见）。
        _, historic_signals = self.resolve()
        self.assertEqual(historic_signals[target], first_signals[target])
        self.assertEqual(historic_signals[target].value, 12.0)
        self.assertIsNone(historic_signals[target].reason)
        # 迟到记录交付后的查询才能采用新读数。
        _, later_signals = self.resolve(self.clock + 30)
        self.assertEqual(later_signals[target].value, 99.0)
