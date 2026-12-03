from dataclasses import replace
import unittest

from ruralhandoff.fixtures import load_scenario, load_settings
from ruralhandoff.route_handbooks.contracts import RouteHandbooksEntry
from ruralhandoff.route_clearance.contracts import RouteClearanceDemand
from ruralhandoff.lost_property_terms.contracts import LostPropertyTermsInquiry
from ruralhandoff.lost_property_terms.service import token_values
from ruralhandoff.handbook_review.contracts import HandbookReviewFeature
from ruralhandoff.clause_discovery.contracts import ClauseDiscoveryMatch
from ruralhandoff.answer_spans.contracts import AnswerSpansCandidate, AnswerSpansDecisionInput
from ruralhandoff.answer_spans.selection import plan


class TestDecision(unittest.TestCase):
    def setUp(self):
        self.settings = load_settings()
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:3]
        self.candidates = tuple(AnswerSpansCandidate(RouteHandbooksEntry.read(row), ClauseDiscoveryMatch(row['identifier'],(),0.17,0.85),
                                          HandbookReviewFeature(value,'live',0,None))
                                for row, value in zip(rows, (12, 4, 6)))
        first = scenario['query']
        terms = token_values('落物交接')
        self.view = AnswerSpansDecisionInput(LostPropertyTermsInquiry('落物交接', terms, (), (), (), (), {}), RouteClearanceDemand.read(first,'reader'),
                                  first['at'],first['limit'],first['subject'],first['request_id'],(),{})

    def decide(self, candidates=None, view=None):
        return plan(self.candidates if candidates is None else candidates, view or self.view, self.settings)

    def test_empty_candidates_have_typed_reason(self):
        self.assertEqual(self.decide(()).reasons, {'no_candidates':1})

    def test_online_business_outcome_from_measured_inputs(self):
        result = self.decide()
        self.assertEqual(result.status, 'cited')
        self.assertTrue(result.lines)
        supplied = {item.clause_ref:item.entry.processing_places for item in self.candidates}
        self.assertTrue(all(0 < item.quantity <= supplied[item.candidate.clause_ref] for item in result.lines))

    def test_optional_order_is_deterministic(self):
        result = self.decide()
        backwards = self.decide(tuple(reversed(self.candidates)))
        self.assertEqual(backwards, result)

    def test_display_budget_caps_recommendations(self):
        result = self.decide(view=replace(self.view,limit=1))
        self.assertLessEqual(len(result.lines),1)

    def test_domain_edge_changes_actual_recommendation(self):
        result = self.decide()
        contents = {c.clause_ref:c.entry.original_paragraph for c in self.candidates}
        for citation in result.details['citations']:
            self.assertEqual(contents[citation['identifier']][citation['start']:citation['end']],citation['quote'])
        miss = replace(self.view,query=replace(self.view.query,terms=('zz',)))
        self.assertEqual(self.decide(view=miss).status,'no_supported_answer')

    def test_explanation_tracks_the_returned_items(self):
        result = self.decide()
        documents = result.describe()['items']
        observed = {item.clause_ref:item.feature.value for item in self.candidates}
        for item in documents:
            self.assertEqual(item['signals']['value'], observed[item['identifier']])
            self.assertTrue(item['reason'])

    def _candidate(self, row, feature):
        return AnswerSpansCandidate(RouteHandbooksEntry.read(row),
                                    ClauseDiscoveryMatch(row['identifier'], (), 0.17, 0.85), feature)

    def test_baseline_cannot_outrank_a_measured_clause(self):
        # 实测条文复核间隔更大，但兜底条文不得凭借较小的默认间隔排到前面。
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:3]
        measured = self._candidate(rows[0], HandbookReviewFeature(40.0, 'registered_origin', 5, None))
        fallback = self._candidate(rows[1], HandbookReviewFeature(36.0, 'baseline', None, 'expired_observation'))
        result = self.decide((measured, fallback))
        self.assertEqual([line.candidate.clause_ref for line in result.lines],
                         [measured.clause_ref, fallback.clause_ref])
        guidance = {item['identifier']: item['desk_guidance'] for item in result.describe()['items']}
        self.assertTrue(guidance[measured.clause_ref]['actionable'])
        self.assertFalse(guidance[fallback.clause_ref]['actionable'])
        self.assertEqual(guidance[fallback.clause_ref]['tier'], 'baseline')

    def test_pending_review_sits_between_measured_and_baseline(self):
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:3]
        measured = self._candidate(rows[0], HandbookReviewFeature(40.0, 'registered_origin', 5, None))
        pending = self._candidate(rows[1], HandbookReviewFeature(
            38.0, 'cross_origin_review', 2, 'cross_origin_review', (), 'cross_origin_review', ()))
        fallback = self._candidate(rows[2], HandbookReviewFeature(36.0, 'baseline', None, 'expired_observation'))
        result = self.decide((fallback, pending, measured))
        self.assertEqual([line.candidate.clause_ref for line in result.lines],
                         [measured.clause_ref, pending.clause_ref, fallback.clause_ref])

    def test_only_disputed_clauses_are_reference_only(self):
        # 班线上只剩争议条文可查时，问答仍判断其仅供值台参考而非直接照办。
        scenario = load_scenario()
        row = scenario['catalog']['changes'][0]
        disputed = self._candidate(row, HandbookReviewFeature(
            12.0, 'cross_origin_review', 4, 'cross_origin_review', (), 'cross_origin_review', ()))
        result = self.decide((disputed,))
        self.assertEqual(result.status, 'cited_reference')
        self.assertEqual(result.details['actionable_identifiers'], [])
        self.assertEqual(result.details['reference_only_identifiers'], [disputed.clause_ref])
        line = result.describe()['items'][0]
        self.assertEqual(line['reason'], 'handoff_rule_reference_only')
        self.assertFalse(line['desk_guidance']['actionable'])
        self.assertEqual(line['desk_guidance']['review_state'], 'cross_origin_review')

    def test_mixed_answer_keeps_actionable_status_while_flagging_disputes(self):
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:2]
        measured = self._candidate(rows[0], HandbookReviewFeature(12.0, 'registered_origin', 3, None))
        disputed = self._candidate(rows[1], HandbookReviewFeature(
            8.0, 'cross_origin_review', 2, 'cross_origin_review', (), 'cross_origin_review', ()))
        result = self.decide((disputed, measured))
        self.assertEqual(result.status, 'cited')
        self.assertEqual(result.details['actionable_identifiers'], [measured.clause_ref])
        self.assertEqual(result.details['reference_only_identifiers'], [disputed.clause_ref])
        reasons = {item['identifier']: item['reason'] for item in result.describe()['items']}
        self.assertEqual(reasons[measured.clause_ref], 'handoff_rule_with_quote')
        self.assertEqual(reasons[disputed.clause_ref], 'handoff_rule_reference_only')
