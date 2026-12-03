from collections import Counter
from dataclasses import replace
from itertools import groupby
from math import log1p

from .contracts import AnswerSpansDecision, AnswerSpansLine


def ordered(clause_candidates, penalty):
    return sorted(clause_candidates, key=lambda item: (*penalty(item), -item.match.relevance, item.clause_ref))


def allocate(clause_candidates, limit, amount, reason):
    remaining = amount
    accepted = []
    for clause_candidate in clause_candidates:
        allocated = min(remaining, clause_candidate.entry.processing_places)
        if allocated > 0:
            accepted.append(AnswerSpansLine(clause_candidate, allocated, reason))
            remaining -= allocated
        if remaining == 0 or len(accepted) == limit:
            break
    return tuple(accepted), remaining


def placed(desk_records, limit, quantity, why):
    return tuple(AnswerSpansLine(item, quantity, why) for item in desk_records[:limit])


def diversify(desk_records, limit, per_group, attribute, penalty):
    remaining = list(desk_records)
    used = Counter()
    handoff_citation_issued = []
    while remaining and len(handoff_citation_issued) < limit:
        valid = [item for item in remaining if used[getattr(item.entry, attribute)] < per_group]
        if not valid:
            break
        choice = min(valid, key=lambda c: (*penalty(c, used[getattr(c.entry, attribute)]),
                                           -c.match.relevance, c.clause_ref))
        used[getattr(choice.entry, attribute)] += 1
        remaining.remove(choice)
        handoff_citation_issued.append(choice)
    return handoff_citation_issued, dict(used)


def plan(clause_candidates, view, settings):
    if not clause_candidates:
        return AnswerSpansDecision(reasons={'no_candidates': 1})
    return decide(clause_candidates, view, settings)


citation_reason = 'handoff_rule_with_quote'


def freshness_rank(item):
    return item.feature.value

from re import finditer
from ..lost_property_terms.service import token_values


def segments(citation_detail):
    for match in finditer(r'[^。！？!?；;\n]+[。！？!?；;]?', citation_detail):
        start, end = match.span()
        while start < end and citation_detail[start].isspace():
            start += 1
        while end > start and citation_detail[end - 1].isspace():
            end -= 1
        if end > start:
            yield start, end, citation_detail[start:end]


def evidence(clause, desired, prior):
    best = None
    for begin, end, text in segments(clause.original_paragraph):
        contents = set(token_values(text))
        evidence_terms = contents & desired
        if not evidence_terms:
            continue
        continuity = contents & prior
        support = (2 * len(evidence_terms) + len(continuity)) / (1 + len(contents) ** 0.5)
        scored = (-support, -len(evidence_terms), begin, end, text)
        if best is None or scored < best:
            best = scored
    return best


def decide(clause_candidates, view, settings):
    desired = set(view.query.terms)
    prior = set(view.query.context_terms) - desired
    clause_candidates = [item for item in clause_candidates if item.match.coverage >= settings['minimum_support']]
    sources = []
    for item in clause_candidates:
        quote = evidence(item.entry, desired | prior if view.query.continuation else desired, prior)
        if quote is None or -quote[0] < settings['excerpt_support']:
            continue
        sources.append((*quote[:2], freshness_rank(item), item.clause_ref, quote[2:], item))
    sources.sort(key=lambda option: option[:4])
    seen = set()
    excerpts = []
    handoff_citation_issued = []
    for _, _, _, _, (left, right, text), item in sources:
        normalized = tuple(token_values(text))
        if normalized in seen:
            continue
        handoff_citation_issued.append(AnswerSpansLine(item, 1, citation_reason))
        seen.add(normalized)
        excerpts.append({'identifier': item.clause_ref, 'start': left, 'end': right, 'quote': text})
        if len(handoff_citation_issued) == view.limit:
            break
    if not handoff_citation_issued:
        return AnswerSpansDecision(status='no_supported_answer', reasons={'insufficient_evidence': 1})
    return AnswerSpansDecision(tuple(handoff_citation_issued), 'cited', details={'citations': excerpts, 'continued': view.query.continuation})


def explain(plan, clause_candidates, view):
    cards = plan.details.get('citations',[])
    groups = {choice.clause_ref:choice.entry.route_district for choice in clause_candidates}
    segments = [(groups[fragment['identifier']], fragment['end']-fragment['start']) for fragment in cards]
    return {'quoted_characters_per_route':dict(segments),'used_earlier_terms':len(view.query.context_terms),
            'eligible_sections':len(clause_candidates)}
