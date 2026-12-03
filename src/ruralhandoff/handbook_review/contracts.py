from dataclasses import dataclass, field

from ..storage import Problem, as_object, key, number, whole

LABEL = 'validated_hours'
CURRENT = 'h'
LEGACY = 'min'

# 实测正常且各方读数对得上的条文，值台可照办。
TIER_MEASURED = 'measured'
# 登记点与别站读数对不上，条文只能先供参考，等新读数对齐。
TIER_PENDING_REVIEW = 'pending_review'
# 观测过期或格式不合，回退到目录默认间隔，不能顶到实测条文前面。
TIER_BASELINE = 'baseline'

PENDING_REVIEW_REASON = 'cross_origin_review'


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
class OriginSnapshot:
    """单个来源在查询时点的最新可用读数。"""
    origin: str
    sampled: int
    received: int
    value: float

    def describe(self):
        return {'origin': self.origin, 'sampled': self.sampled, 'received': self.received, 'value': self.value}


@dataclass(frozen=True)
class HandbookReviewFeature:
    value: float
    source: str
    age: int | None
    reason: str | None
    observations: tuple[tuple[str, int], ...] = ()
    review_state: str | None = None
    snapshots: tuple[OriginSnapshot, ...] = ()

    @property
    def tier(self):
        if self.review_state == PENDING_REVIEW_REASON:
            return TIER_PENDING_REVIEW
        if self.age is None:
            return TIER_BASELINE
        return TIER_MEASURED

    @property
    def actionable(self):
        # 只有实测正常、读数对得上的规程才可直接照办；待复核与兜底均仅供参考。
        return self.tier == TIER_MEASURED

    def describe(self):
        return {'field': LABEL, 'value': self.value, 'unit': CURRENT, 'source': self.source,
                'age': self.age, 'reason': self.reason, 'observations': self.observations,
                'tier': self.tier, 'actionable': self.actionable,
                'review_state': self.review_state,
                'origins': [snapshot.describe() for snapshot in self.snapshots]}
