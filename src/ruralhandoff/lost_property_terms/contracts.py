from dataclasses import dataclass
import unicodedata

from ..storage import Problem, key, whole


def fold(text):
    return unicodedata.normalize('NFKC', text).casefold()


@dataclass(frozen=True)
class LostPropertyTermsLexeme:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class LostPropertyTermsAlias:
    source: str
    target: str
    priority: int
    scope: str

    @classmethod
    def read(cls, handoff_citation_form):
        if not isinstance(handoff_citation_form, dict):
            raise Problem('invalid_alias', 'alias entries must be objects')
        source = ' '.join(fold(key(handoff_citation_form.get('source'), 'source')).split())
        clause_rating_target = ' '.join(fold(key(handoff_citation_form.get('target'), 'target')).split())
        if source == clause_rating_target:
            raise Problem('identity_alias', source)
        priority = whole(handoff_citation_form.get('priority', 0), 'priority', 0, 999)
        scope = key(handoff_citation_form.get('scope', '*'), 'scope')
        return cls(source, clause_rating_target, priority, scope)


@dataclass(frozen=True)
class LostPropertyTermsInquiry:
    text: str
    terms: tuple[str, ...]
    context_terms: tuple[str, ...]
    anchors: tuple[str, ...]
    excluded: tuple[str, ...]
    replacements: tuple[tuple[int, int, str], ...]
    edition: dict
    continuation: bool = False
