from ..storage import fingerprint
from .contracts import ClauseDiscoveryMatch, ClauseDiscoveryRetrieval
from .matching import channel_counts, fractions, fused, hit_spans, inspect, lexical, prepared, secondary


class ClauseDiscoveryFinder:
    def __init__(self, settings):
        self.settings = settings

    def search(self, passenger_case_terms, clause_entries, versions):
        # The key describes the filtered index, not any hidden documents or other requests.
        cue = tuple(dict.fromkeys((*passenger_case_terms.terms, *passenger_case_terms.context_terms)))
        support = [clause.clause_ref for clause in clause_entries]
        context = fingerprint({'query': cue, 'index_inputs': versions, 'eligible': sorted(support)})
        if not clause_entries:
            return ClauseDiscoveryRetrieval((), context, {}, 'all_candidates_filtered')
        postings, lengths = prepared(tuple(clause_entries), fingerprint(versions))
        phrase = lexical(postings, lengths, cue)
        extra = secondary(passenger_case_terms, clause_entries, cue)
        head = self.settings['per_channel']
        channels = {'terms': phrase, 'ordered_titles': extra}
        if passenger_case_terms.context_terms and not set(passenger_case_terms.context_terms) <= set(passenger_case_terms.terms):
            channels['prior_turn'] = lexical(postings, lengths, passenger_case_terms.context_terms)
        return self.combine(channels, set(support), (postings,lengths), cue, context, head, passenger_case_terms, clause_entries)

    def combine(self, channels, clause_rating_permitted, index, cue, context, head, passenger_case_terms, clause_entries):
        handbook_rows = fused(channels, clause_rating_permitted, self.settings['rrf_floor'], head)
        portion = fractions(index[0], cue, handbook_rows)
        picks = []
        for clause_reference, values in handbook_rows.items():
            relevance = sum(values[channel] * self.settings['weights'].get(channel, 1.0) for channel in values)
            picks.append(ClauseDiscoveryMatch(clause_reference, tuple(sorted(values.items())), relevance, portion.get(clause_reference, 0.0)))
        picks.sort(key=lambda item: (-item.relevance, -item.coverage, item.clause_ref))
        handoff_citation_issued = tuple(picks[:self.settings['candidate_limit']])
        counts = channel_counts(handbook_rows, channels)
        return ClauseDiscoveryRetrieval(handoff_citation_issued, context, counts, None if handoff_citation_issued else 'no_relevant_terms',
                         inspect(passenger_case_terms,index,handoff_citation_issued,clause_entries) | {'title_matches':hit_spans(clause_entries,handoff_citation_issued,cue)})
