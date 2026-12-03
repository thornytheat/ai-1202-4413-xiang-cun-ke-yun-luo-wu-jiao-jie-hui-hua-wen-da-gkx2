from collections import Counter
from dataclasses import asdict
import json

from ..storage import Problem, fingerprint
from .contracts import QuoteRegisterBinding


OUTPUT = 'handoff_quotes'


def assemble(passenger_case, passenger_case_terms, clause_hits, property_return_review, handoff_citation, binding, lookup):
    handoff_citation_payload = handoff_citation.describe()
    handoff_citation_issued, visible, state = handoff_citation_payload.pop('items'),property_return_review.accepted,handoff_citation_payload.pop('status')
    constraints = {'eligible_count':len(visible),'rejected':property_return_review.reasons,'binding':binding.describe()}
    readback = {'context_terms':list(dict.fromkeys([*passenger_case_terms.terms,*passenger_case_terms.context_terms])),
                'referenced_receipt':passenger_case.get('from_request') if passenger_case_terms.continuation else None}
    outputs = {'handoff_quotes':handoff_citation_issued,'outcome':state,'details':handoff_citation_payload,'selection':lookup(handoff_citation_issued,passenger_case,handoff_citation_payload)}
    return {**outputs,**constraints,**readback,
            'request_id':passenger_case['request_id'],'subject':passenger_case['subject'],'as_of':passenger_case['at'],
            'query':{'normalized':passenger_case_terms.text,'anchors':passenger_case_terms.anchors,'replacements':passenger_case_terms.replacements},
            'retrieval':{'channels':clause_hits.channels,'diagnostics':clause_hits.diagnostics,'fallback':clause_hits.reason}}


def verified(lost_property_result, versions):
    handoff_citation_form = lost_property_result['binding']
    holder = QuoteRegisterBinding(handoff_citation_form['query_editions'], handoff_citation_form['live_editions'], handoff_citation_form['retrieval_key'])
    outdated = holder.outdated(versions)
    if outdated:
        raise Problem('edition_changed', ', '.join(outdated), 409)
    return lost_property_result


def event_target(lost_property_result, item, kind):
    if kind == 'zero_results':
        if item or lost_property_result[OUTPUT]:
            raise Problem('unexpected_result_feedback', 'zero_results requires an empty result')
        return ''
    if item not in {line['identifier'] for line in lost_property_result[OUTPUT]}:
        raise Problem('item_not_presented', 'item is not part of this receipt')
    return lost_property_result['details'].get('delivery_keys', {}).get(item, item)


def occurrences(handbook_transaction, duty_agent, subject, at, window, kinds, global_events):
    statement = 'SELECT item_id,kind,happened,extra,principal FROM actions WHERE happened BETWEEN ? AND ? ORDER BY happened DESC,action_id'
    values = [max(0,at-window)+1,at]
    citation_events = []
    for code,kind,seconds,raw,writer in handbook_transaction.sql.execute(statement,values):
        if kind not in kinds:
            continue
        if global_events or (writer == duty_agent and json.loads(raw)['subject'] == subject):
            citation_events.append(dict(kind=kind,item_id=code,happened=seconds))
        if len(citation_events) >= 4000:
            break
    return tuple(citation_events)


def action_signature(action):
    return fingerprint(asdict(action))


def pick_totals(picks):
    handoff_citation_chosen = Counter()
    allocated = 0
    for item in picks:
        handoff_citation_chosen[item['source']] += 1
        allocated += item['quantity']
    return handoff_citation_chosen, allocated


def outcome_view(picks, passenger_case, handbook_data):
    return {'clauses': len(handbook_data.get('citations', [])), 'route_desks': sorted({item['district'] for item in picks}),
            'source_order': [item['identifier'] for item in picks]}
