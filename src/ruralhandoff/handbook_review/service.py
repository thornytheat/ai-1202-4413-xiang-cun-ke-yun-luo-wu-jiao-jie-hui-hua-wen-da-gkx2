from .history import freshness, partition_observations, reconcile, select, selection_counts


class HandbookReviewObservations:
    def __init__(self, settings):
        self.settings = settings

    def append(self, handbook_transaction, handoff_citation_form):
        latest = handbook_transaction.edition('observations')
        handbook_rows, handoff_citation_rejects = reconcile(latest.value or (), handoff_citation_form.get('rows'))
        actual = handbook_transaction.append('observations', handoff_citation_form.get('expected_generation'), handoff_citation_form.get('effective_at'), handbook_rows)
        return {'edition': actual.marker, 'stored': len(handbook_rows), 'rejected': handoff_citation_rejects}

    def at(self, handbook_transaction, clause_entries, as_of):
        active = handbook_transaction.edition('observations',at=as_of)
        partition = partition_observations(active,clause_entries)
        reading = {clause_record.clause_ref:select(partition.get(clause_record.clause_ref,()),as_of,clause_record.default_review_hours,self.settings)
                   for clause_record in clause_entries}
        return active.marker, reading
