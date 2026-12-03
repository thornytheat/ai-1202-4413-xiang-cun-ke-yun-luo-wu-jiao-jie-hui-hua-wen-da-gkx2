from math import isfinite

from ..storage import Problem
from .contracts import AnswerSpansCandidate, AnswerSpansDecisionInput
from .selection import explain, plan


class AnswerSpansDeskDecision:
    def __init__(self, settings):
        self.settings = settings

    def choose(self, clause_entries, clause_hits, reviewed_hours_signals, inquiry, passenger_case_demand, passenger_case, at, citation_events, control=None):
        by_identifier = {clause.clause_ref: clause for clause in clause_entries}
        clause_candidates = []
        for match in clause_hits:
            item = by_identifier.get(match.clause_ref)
            reviewed_hours_feature = reviewed_hours_signals.get(match.clause_ref)
            if item is None or reviewed_hours_feature is None:
                raise Problem('candidate_context_changed', 'inconsistent catalog, retrieval or feature input', 409)
            clause_candidates.append(AnswerSpansCandidate(item, match, reviewed_hours_feature))
        environment = AnswerSpansDecisionInput(inquiry, passenger_case_demand, at, passenger_case['limit'], passenger_case['subject'],
                                    passenger_case['request_id'], tuple(citation_events), control or {})
        handoff_citation_selection = plan(tuple(clause_candidates), environment, self.settings)
        self.validate(handoff_citation_selection, by_identifier, environment)
        handoff_citation_selection.details['allocation_notes'] = explain(handoff_citation_selection, clause_candidates, environment)
        return handoff_citation_selection

    def validate(self, plan_result, indexed, passenger_case):
        encountered = {}
        for line in plan_result.lines:
            clause_candidate = line.candidate
            item = clause_candidate.clause_ref
            if item in encountered or len(encountered) >= passenger_case.limit:
                raise Problem('invalid_selection_count','too many recommendations',409)
            if not (0 < line.quantity <= indexed[item].processing_places and isfinite(clause_candidate.feature.value)):
                raise Problem('invalid_selection_quantity','quantity exceeds catalog',409)
            encountered[item] = line.quantity
        if self.settings.get('collective_amount') and passenger_case.demand.amount < sum(encountered.values()):
            raise Problem('invalid_selection_quantity','suggested units exceed requested units',409)
        self.verify_evidence(plan_result,indexed)

    def verify_evidence(self, plan_result, indexed):
        identifiers = [line.candidate.clause_ref for line in plan_result.lines]
        if not self.settings['citations']:
            return
        source_ids = []
        for span in plan_result.details.get('citations', ()):
            clause_ref = span['identifier']
            clause = indexed.get(clause_ref)
            if clause is None or clause.original_paragraph[span['start']:span['end']] != span['quote']:
                raise Problem('citation_changed', 'citation no longer maps to its exact source', 409)
            source_ids.append(clause_ref)
        if source_ids != identifiers:
            raise Problem('citation_missing', 'every answer must have the matching source span', 409)
