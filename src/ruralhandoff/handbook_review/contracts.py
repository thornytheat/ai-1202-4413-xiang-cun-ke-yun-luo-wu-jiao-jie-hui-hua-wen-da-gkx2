from dataclasses import dataclass

from ..storage import Problem, as_object, key, number, whole

LABEL = 'validated_hours'
CURRENT = 'h'
LEGACY = 'min'


@dataclass(frozen=True)
class HandbookReviewObservation:
    clause_ref: str
    sampled: int
    received: int
    schema: int
    unit: str
    value: float
    origin: str

    @classmethod
    def read(cls, raw):
        handbook_row = as_object(raw, 'observation')
        if handbook_row.get('field') != LABEL:
            raise Problem('unknown_feature', LABEL)
        sampled = whole(handbook_row.get('sampled'), 'sampled')
        received = whole(handbook_row.get('received'), 'received')
        if received < sampled:
            raise Problem('observation_clock_order', 'received before sampling')
        unit = key(handbook_row.get('unit'), 'unit')
        schema = whole(handbook_row.get('schema'), 'schema', 1, 100)
        reviewed_hours_value = number(handbook_row.get('value'), 'value')
        return cls(key(handbook_row.get('identifier'), 'identifier'), sampled, received,
                   schema, unit, reviewed_hours_value, key(handbook_row.get('origin'), 'origin'))

    @property
    def unique_key(self):
        return self.clause_ref, self.sampled, self.received, self.schema, self.origin


@dataclass(frozen=True)
class HandbookReviewFeature:
    value: float
    source: str
    age: int | None
    reason: str | None
    observations: tuple[tuple[str, int], ...] = ()

    def describe(self):
        return {'field': LABEL, 'value': self.value, 'unit': CURRENT, 'source': self.source,
                'age': self.age, 'reason': self.reason, 'observations': self.observations}
