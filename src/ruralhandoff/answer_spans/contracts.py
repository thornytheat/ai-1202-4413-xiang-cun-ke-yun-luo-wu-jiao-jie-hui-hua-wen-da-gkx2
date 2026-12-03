from dataclasses import dataclass, field


@dataclass(frozen=True)
class AnswerSpansCandidate:
    entry: object
    match: object
    feature: object

    @property
    def clause_ref(self):
        return self.entry.clause_ref


@dataclass(frozen=True)
class AnswerSpansLine:
    candidate: AnswerSpansCandidate
    quantity: int
    reason: str

    def describe(self):
        clause_record = self.candidate.entry
        feature = self.candidate.feature
        return {'identifier': clause_record.clause_ref, 'title': clause_record.handbook_title, 'source': clause_record.source,
                'district': clause_record.route_district, 'category': clause_record.handoff_kind, 'quantity': self.quantity,
                'reason': self.reason, 'capacity': clause_record.processing_places, 'handoff_level': clause_record.sensitivity_level,
                'until': clause_record.retired_at, 'signals': feature.describe(),
                'desk_guidance': {'actionable': feature.actionable, 'tier': feature.tier,
                                  'review_state': feature.review_state,
                                  'origin_readings': [snapshot.describe() for snapshot in feature.snapshots]},
                'retrieval': self.candidate.match.describe()}


@dataclass(frozen=True)
class AnswerSpansDecision:
    lines: tuple[AnswerSpansLine, ...] = ()
    status: str = 'no_match'
    reasons: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)

    def describe(self):
        return {'status': self.status, 'items': [line.describe() for line in self.lines],
                'reason_counts': self.reasons, **self.details}


@dataclass(frozen=True)
class AnswerSpansDecisionInput:
    query: object
    demand: object
    at: int
    limit: int
    subject: str
    as_of_receipt: str
    events: tuple[dict, ...]
    control: dict
