from dataclasses import dataclass

from ..storage import Problem, as_object, key


@dataclass(frozen=True)
class QuoteRegisterAction:
    action_id: str
    request_id: str
    kind: str
    item_id: str
    note: str | None

    @classmethod
    def read(cls, handoff_citation_payload):
        handbook_row = as_object(handoff_citation_payload, 'feedback')
        description = key(handbook_row['note'], 'note', 400) if handbook_row.get('note') else None
        kind = key(handbook_row.get('kind'), 'kind')
        item = handbook_row.get('item_id')
        return cls(key(handbook_row.get('action_id'), 'action_id'), key(handbook_row.get('request_id'), 'request_id'),
                   kind, key(item, 'item_id') if item is not None else '', description)


@dataclass(frozen=True)
class QuoteRegisterBinding:
    decision_versions: dict
    live_versions: dict
    retrieval_key: str

    def outdated(self, reviewed_hours_observed):
        return sorted(section for section, expected in self.live_versions.items() if reviewed_hours_observed.get(section) != expected)

    def describe(self):
        return {'query_editions': self.decision_versions, 'live_editions': self.live_versions,
                'retrieval_key': self.retrieval_key}
