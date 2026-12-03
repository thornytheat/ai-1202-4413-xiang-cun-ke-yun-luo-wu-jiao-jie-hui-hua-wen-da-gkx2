from collections import Counter, defaultdict
from math import log1p

from ..lost_property_terms.contracts import fold
from ..lost_property_terms.service import token_values


def reversed_fields(clause_entries):
    handbook_rows = []
    for handoff_citation_form in clause_entries:
        text = [*token_values(handoff_citation_form.original_paragraph), *token_values(handoff_citation_form.handbook_title), *token_values(handoff_citation_form.handbook_title)]
        for label in handoff_citation_form.subject_tags:
            text.extend(token_values(label))
        handbook_rows.append((handoff_citation_form.clause_ref, Counter(text)))
    dictionary = defaultdict(dict)
    for docid, frequencies in handbook_rows:
        for word, n in frequencies.items():
            dictionary[word][docid] = n
    return dictionary, {docid: frequencies.total() for docid, frequencies in handbook_rows}


def lexical(postings, lengths, terms):
    from math import log

    volume = len(lengths)
    if not volume or not sum(lengths.values()):
        return {}
    center = sum(lengths.values()) / volume
    hits = defaultdict(float)
    for word in sorted(set(terms)):
        encountered = postings.get(word, {})
        rarity = log((volume + 1) / (len(encountered) + 0.5))
        for handoff_citation_form, frequency in encountered.items():
            pivot = 0.65 + 0.35 * lengths[handoff_citation_form] / center
            adjusted = frequency / pivot + .5
            hits[handoff_citation_form] += rarity * 2.2 * adjusted / (1.2 + adjusted)
    return hits


def fractions(postings, terms, identifiers):
    term_set = set(terms)
    if not term_set:
        return {}
    hits = Counter(clause_reference for word in term_set for clause_reference in postings.get(word, {}))
    return {clause_reference: hits[clause_reference] / len(term_set) for clause_reference in identifiers}


def fused(channels, clause_rating_permitted, base, limit):
    from .contracts import valid_scores

    ranks = defaultdict(dict)
    for channel, route_current in channels.items():
        route_current = valid_scores(route_current, clause_rating_permitted)
        handbook_previous = None
        rank = 0
        for place, (clause_reference, reviewed_hours_value) in enumerate(sorted(route_current.items(), key=lambda pair: (-pair[1], pair[0])), 1):
            if reviewed_hours_value != handbook_previous:
                rank = place
                handbook_previous = reviewed_hours_value
            if rank > limit:
                break
            ranks[clause_reference][channel] = 1 / (base + rank)
    return ranks


def secondary(passenger_case_terms, clause_entries, cue):
    scores = {}
    for clause in clause_entries:
        title = token_values(clause.handbook_title)
        prior = [0] * (len(title) + 1)
        for token in passenger_case_terms.terms[:64]:
            route_current = [0]
            for column, label in enumerate(title, 1):
                route_current.append(prior[column-1] + 1 if token == label else max(prior[column], route_current[-1]))
            prior = route_current
        if prior[-1] >= min(2, len(passenger_case_terms.terms)):
            scores[clause.clause_ref] = prior[-1] ** 2 / max(1, len(title))
    return scores

from functools import lru_cache


@lru_cache(maxsize=8)
def prepared(clause_entries, edition_key):
    return reversed_fields(clause_entries)


def channel_counts(by_identifier, flags):
    totals = dict.fromkeys(flags, 0)
    for votes in by_identifier.values():
        for channel in votes:
            totals[channel] += 1
    return totals


def inspect(passenger_case_terms, index, clause_ranked, documents):
    direct = Counter()
    conditional = set(passenger_case_terms.context_terms) - set(passenger_case_terms.terms)
    postings, _ = index
    for term in sorted(conditional):
        direct.update(postings.get(term,{}).keys())
    return {'prior_turn_applied':passenger_case_terms.continuation,'visible_manual_count':len(documents),
            'context_supported_clauses':[option.clause_ref for option in clause_ranked if direct[option.clause_ref]]}

def hit_spans(documents, clause_ranked, cue):
    # Show original title intervals without disclosing any text from hidden documents.
    from ..lost_property_terms.service import tokenize

    by_ref = {handbook_edition.clause_ref:handbook_edition for handbook_edition in documents}
    words = set(cue)
    lost_property_result = {}
    for hit in clause_ranked:
        title = by_ref[hit.clause_ref].handbook_title
        material = {}
        for occurrence in tokenize(title):
            if occurrence.text not in words:
                continue
            interval = occurrence.start, occurrence.end
            material[interval] = title[interval[0]:interval[1]]
            if len(material) == 8:
                break
        if material:
            lost_property_result[hit.clause_ref] = [{'start':left,'end':right,'text':text}
                                      for (left,right),text in sorted(material.items())]
    return lost_property_result
