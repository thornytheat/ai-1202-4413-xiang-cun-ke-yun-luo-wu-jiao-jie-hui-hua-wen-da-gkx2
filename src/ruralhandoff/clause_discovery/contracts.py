from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class ClauseDiscoveryMatch:
    clause_ref: str
    strengths: tuple[tuple[str, float], ...]
    relevance: float
    coverage: float

    def describe(self):
        return {'relevance': round(self.relevance, 8), 'coverage': round(self.coverage, 6),
                'channels': {clause_name: round(reviewed_hours_value, 6) for clause_name, reviewed_hours_value in self.strengths}}


@dataclass(frozen=True)
class ClauseDiscoveryRetrieval:
    matches: tuple[ClauseDiscoveryMatch, ...]
    context_key: str
    channels: dict[str, int]
    reason: str | None
    diagnostics: dict = field(default_factory=dict)


def valid_scores(scores, clause_rating_permitted):
    return {clause_reference: reviewed_hours_value for clause_reference, reviewed_hours_value in scores.items() if clause_reference in clause_rating_permitted
            and isfinite(reviewed_hours_value) and reviewed_hours_value > 0}
