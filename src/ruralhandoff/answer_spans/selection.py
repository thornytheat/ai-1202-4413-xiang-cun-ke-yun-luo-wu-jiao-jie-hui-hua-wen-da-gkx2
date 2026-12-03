from collections import Counter
from dataclasses import replace
from itertools import groupby
from math import log1p

from ..handbook_review.contracts import TIER_BASELINE, TIER_MEASURED, TIER_PENDING_REVIEW
from .contracts import AnswerSpansDecision, AnswerSpansLine


# 引文次序的观测分层：实测正常在前，待复核居中，回退默认间隔的条文不得顶到实测条文之前。
TIER_ORDER = {TIER_MEASURED: 0, TIER_PENDING_REVIEW: 1, TIER_BASELINE: 2}
citation_reason = 'handoff_rule_with_quote'
reference_only_reason = 'handoff_rule_reference_only'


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


def freshness_rank(item):
    # 先按观测分层，再按复核间隔数值；同层内仍保持原有数值次序，跨层不允许兜底反超实测。
    return TIER_ORDER.get(item.feature.tier, TIER_ORDER[TIER_BASELINE]), item.feature.value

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
        tier, reviewed_hours_value = freshness_rank(item)
        sources.append((tier, reviewed_hours_value, *quote[:2], item.clause_ref, quote[2:], item))
    # 观测分层优先于段落在原文中的位置：默认间隔或待复核的条文不能顶到实测正常条文之前。
    sources.sort(key=lambda option: option[:5])
    seen = set()
    excerpts = []
    handoff_citation_issued = []
    for _, _, _, _, _, (left, right, text), item in sources:
        normalized = tuple(token_values(text))
        if normalized in seen:
            continue
        reason = citation_reason if item.feature.actionable else reference_only_reason
        handoff_citation_issued.append(AnswerSpansLine(item, 1, reason))
        seen.add(normalized)
        excerpts.append({'identifier': item.clause_ref, 'start': left, 'end': right, 'quote': text})
        if len(handoff_citation_issued) == view.limit:
            break
    if not handoff_citation_issued:
        return AnswerSpansDecision(status='no_supported_answer', reasons={'insufficient_evidence': 1})
    actionable = [line for line in handoff_citation_issued if line.candidate.feature.actionable]
    # 班线上仍有可照办规程时正常签发；只剩争议/兜底条文时，降级为仅供值台参考。
    status = 'cited' if actionable else 'cited_reference'
    return AnswerSpansDecision(tuple(handoff_citation_issued), status,
                               details={'citations': excerpts, 'continued': view.query.continuation,
                                        'actionable_identifiers': [line.candidate.clause_ref for line in actionable],
                                        'reference_only_identifiers': [line.candidate.clause_ref
                                                                       for line in handoff_citation_issued
                                                                       if not line.candidate.feature.actionable]})


def explain(plan, clause_candidates, view):
    cards = plan.details.get('citations', [])
    groups = {choice.clause_ref: choice.entry.route_district for choice in clause_candidates}
    segments = [(groups[fragment['identifier']], fragment['end'] - fragment['start']) for fragment in cards]
    by_identifier = {choice.clause_ref: choice for choice in clause_candidates}
    actionable = [fragment['identifier'] for fragment in cards
                  if by_identifier[fragment['identifier']].feature.actionable]
    return {'quoted_characters_per_route': dict(segments), 'used_earlier_terms': len(view.query.context_terms),
            'eligible_sections': len(clause_candidates), 'actionable_sections': len(actionable),
            'reference_only_sections': len(cards) - len(actionable)}
