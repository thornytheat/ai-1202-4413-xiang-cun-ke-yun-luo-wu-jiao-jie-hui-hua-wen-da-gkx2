from collections import defaultdict
from dataclasses import asdict

from ..storage import Problem, as_object, key, many, whole
from .contracts import RouteHandbooksChange, RouteHandbooksEntry


def change_feed(handbook_rows):
    accepted = defaultdict(list)
    handoff_citation_rejects = []
    for line, raw in enumerate(many(handbook_rows, 'changes'), 1):
        try:
            handbook_row = as_object(raw, 'change')
            clause_reference = key(handbook_row.get('identifier'), 'identifier')
            operation = handbook_row.get('operation')
            sequence = whole(handbook_row.get('sequence'), 'sequence', 1)
            if operation not in ('upsert', 'withdraw'):
                raise Problem('bad_operation', 'use upsert or withdraw')
            clause = RouteHandbooksEntry.read(handbook_row) if operation == 'upsert' else None
            accepted[clause_reference].append(RouteHandbooksChange(line, clause_reference, sequence, clause))
        except Problem as error:
            handoff_citation_rejects.append({'row': line, 'reason': error.code})
    return accepted, handoff_citation_rejects


def consolidate(handbook_rows, handbook_previous):
    accepted, handoff_citation_rejects = change_feed(handbook_rows)
    merged = {clause_reference: dict(state) for clause_reference, state in handbook_previous.items()}
    applied = []
    for clause_reference, changes in sorted(accepted.items()):
        sequence = max(change.sequence for change in changes)
        latest = [change for change in changes if change.sequence == sequence]
        if any(change.entry != latest[0].entry for change in latest[1:]):
            handoff_citation_rejects.extend({'row': change.row, 'reason': 'conflicting_change'} for change in latest)
            continue
        winner = latest[0]
        next_version = {'sequence': sequence, 'entry': asdict(winner.entry) if winner.entry else None}
        old = merged.get(clause_reference)
        if old and sequence <= old['sequence']:
            same = RouteHandbooksEntry.from_snapshot(old['entry']) if old['entry'] is not None else None
            if sequence != old['sequence'] or same != winner.entry:
                handoff_citation_rejects.append({'row': winner.row, 'reason': 'stale_row_sequence'})
            continue
        merged[clause_reference] = next_version
        applied.append(clause_reference)
    return merged, sorted(handoff_citation_rejects, key=lambda rejection: rejection['row']), applied


def restore_heads(prior, latest):
    return dict((clause_ref, {
        'sequence': max(*(snapshot[clause_ref]['sequence'] for snapshot in (prior,latest) if clause_ref in snapshot), 0),
        'entry': prior.get(clause_ref, {}).get('entry'),
    }) for clause_ref in set(prior) | set(latest))


def visible_entries(handbook_version):
    source = handbook_version.value or {}
    return tuple(RouteHandbooksEntry.from_snapshot(item['entry']) for _, item in sorted(source.items()) if item['entry'] is not None)
