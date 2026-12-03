from collections import Counter, defaultdict

from ..lost_property_terms.contracts import fold


def active_policy(gates, at, duty_agent):
    suspended = defaultdict(list)
    audience = {'public'}
    for gate in gates:
        if not gate.published_from <= at < gate.retired_at:
            continue
        if gate.kind == 'allow':
            duty_agent_principal, role = gate.subject.split(':', 1)
            if duty_agent_principal == duty_agent:
                audience.add(role)
        else:
            suspended[(gate.selector, gate.subject)].append(gate.reason)
    return audience, suspended


def blocked(clause, policies):
    # Item-level documentation wins over location-wide restrictions in explanations.
    for clause_name in ('identifier', 'source', 'district', 'category'):
        clause_hits = policies.get((clause_name, getattr(clause, {'identifier': 'clause_ref', 'district': 'route_district', 'category': 'handoff_kind'}.get(clause_name, clause_name))))
        if clause_hits:
            return sorted(clause_hits)[0]
    return None


def prefilter(clause_entries, gates, passenger_case_terms, passenger_case_demand, at, settings):
    permissions, suspensions = active_policy(gates, at, passenger_case_demand.actor)
    visible = {clause_record.clause_ref: clause_record for clause_record in clause_entries if not permissions.isdisjoint(clause_record.permitted_route_roles)}
    policy_hold = {clause_ref: blocked(clause_record,suspensions) for clause_ref,clause_record in visible.items()}
    staged = {clause_ref: rule for clause_ref,rule in policy_hold.items() if rule}
    for clause_ref in visible.keys() - staged.keys():
        clause_record = visible[clause_ref]
        denial = structural_reason(clause_record,passenger_case_demand,passenger_case_terms,at)
        if not denial:
            denial = domain_reason(clause_record,passenger_case_demand,settings)
        if denial is not None:
            staged[clause_ref] = denial
    return tuple(clause_record for clause_ref,clause_record in visible.items() if clause_ref not in staged), dict(sorted(Counter(staged.values()).items()))


def structural_reason(clause, passenger_case_demand, passenger_case_terms, at):
    if not clause.published_from <= at < clause.retired_at:
        return 'window_closed'
    if passenger_case_demand.route_district and clause.route_district != passenger_case_demand.route_district:
        return 'district_mismatch'
    if passenger_case_demand.handoff_kind and clause.handoff_kind != passenger_case_demand.handoff_kind:
        return 'category_mismatch'
    if clause.processing_places <= 0:
        return 'no_capacity'
    source = fold(' '.join((clause.clause_ref, clause.handbook_title, clause.original_paragraph, *clause.subject_tags)))
    if passenger_case_terms.anchors and not all(anchor in source for anchor in passenger_case_terms.anchors):
        return 'wrong_model'
    if any(term in source for term in passenger_case_terms.excluded):
        return 'excluded_phrase'
    return None


def domain_reason(clause, passenger_case_demand, settings):
    if 'training_only' in clause.edition_flags:
        return 'unpublished_handoff_section'
    if passenger_case_demand.sensitivity_level is not None and clause.sensitivity_level < passenger_case_demand.sensitivity_level:
        return 'handoff_level_mismatch'
    return None
