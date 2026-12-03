from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole


@dataclass(frozen=True)
class RouteClearanceGate:
    selector: str
    subject: str
    kind: str
    published_from: int
    retired_at: int
    reason: str

    @classmethod
    def read(cls, raw):
        handbook_row = as_object(raw, 'restriction')
        selector = handbook_row.get('selector')
        kind = handbook_row.get('kind')
        if selector not in ('identifier', 'source', 'district', 'category', 'audience'):
            raise Problem('unknown_selector', 'restriction selector is not recognized')
        if (kind not in ('suspend', 'allow') or (selector == 'audience') != (kind == 'allow')):
            raise Problem('unknown_rule', 'allow rules require audience and suspension requires a catalog selector')
        opens = whole(handbook_row.get('opens'), 'opens')
        closes = whole(handbook_row.get('closes'), 'closes')
        if opens >= closes:
            raise Problem('invalid_window', 'restriction must have a positive interval')
        return cls(selector, key(handbook_row.get('subject'), 'subject'), kind, opens, closes,
                   key(handbook_row.get('reason'), 'reason'))


@dataclass(frozen=True)
class RouteClearanceDemand:
    route_district: str | None
    handoff_kind: str | None
    amount: int
    sensitivity_level: float | None
    actor: str

    @classmethod
    def read(cls, raw, duty_agent):
        district = key(raw['district'], 'district') if 'district' in raw else None
        category = key(raw['category'], 'category') if 'category' in raw else None
        amount = whole(raw.get('amount', 1), 'amount', 1, 100_000)
        measure = number(raw['handoff_level'], 'handoff_level') if 'handoff_level' in raw else None
        return cls(district, category, amount, measure, duty_agent)


@dataclass(frozen=True)
class RouteClearanceReview:
    accepted: tuple
    reasons: dict[str, int]
    edition: dict
