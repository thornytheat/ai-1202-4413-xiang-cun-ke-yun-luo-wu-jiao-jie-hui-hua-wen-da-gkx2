from dataclasses import asdict
from itertools import groupby

from ..storage import Problem, many
from .contracts import RouteClearanceGate, RouteClearanceReview
from .eligibility import prefilter


def compiled_gates(handbook_rows):
    warnings = []
    parsed = []
    for position, handbook_row in enumerate(many(handbook_rows, 'rules'), 1):
        try:
            gate = RouteClearanceGate.read(handbook_row)
            if gate.kind == 'allow':
                parts = gate.subject.split(':')
                if len(parts) != 2 or not all(parts) or parts[0] == 'reader':
                    raise Problem('invalid_grant', 'grant subject must be principal:role')
            parsed.append(gate)
        except Problem as error:
            warnings.append({'row': position, 'reason': error.code})
    from collections import defaultdict

    intervals = defaultdict(list)
    for clause in parsed:
        band = intervals[(clause.kind,clause.selector,clause.subject,clause.reason)]
        band.extend(((clause.published_from, 1), (clause.retired_at, -1)))
    lost_property_result = []
    for (kind,selector,subject,reason), citation_events in sorted(intervals.items()):
        live = 0
        for epoch, increment in sorted(citation_events, key=lambda pair:(pair[0],-pair[1])):
            if live == 0:
                begin = epoch
            live += increment
            if live == 0:
                lost_property_result.append(RouteClearanceGate(selector,subject,kind,begin,epoch,reason))
    return lost_property_result, warnings



class RouteClearanceRestrictions:
    def __init__(self, settings):
        self.settings = settings

    def update(self, handbook_transaction, handoff_citation_form):
        rules = handoff_citation_form.get('rules')
        parsed, handoff_citation_rejects = compiled_gates(rules)
        # An invalid replacement must never silently drop an active closure or ACL.
        if handoff_citation_rejects:
            raise Problem('invalid_restrictions', f'invalid policy rows: {handoff_citation_rejects}')
        handbook_edition = handbook_transaction.append('restrictions', handoff_citation_form.get('expected_generation'), handoff_citation_form.get('effective_at'),
                            [asdict(gate) for gate in parsed])
        return {'edition': handbook_edition.marker, 'rules': len(parsed), 'rejected': handoff_citation_rejects}

    def apply(self, handbook_transaction, clause_entries, passenger_case_terms, passenger_case_demand, at):
        handbook_edition = handbook_transaction.edition('restrictions', at=at)
        gates = tuple(RouteClearanceGate(**rule) for rule in handbook_edition.value or ())
        handoff_citation_issued, handoff_citation_rejects = prefilter(clause_entries, gates, passenger_case_terms, passenger_case_demand, at, self.settings)
        return RouteClearanceReview(handoff_citation_issued, handoff_citation_rejects, handbook_edition.marker)

    def covers(self, handbook_transaction, duty_agent_principal, clause_entries, at):
        from .eligibility import active_policy, blocked

        stored = handbook_transaction.edition('restrictions', at=at)
        grants, suspended = active_policy(tuple(RouteClearanceGate(**handbook_row) for handbook_row in stored.value or ()), at, duty_agent_principal)
        return {clause.clause_ref for clause in clause_entries if clause.published_from <= at < clause.retired_at and
                grants.intersection(clause.permitted_route_roles) and not blocked(clause, suspended)}
