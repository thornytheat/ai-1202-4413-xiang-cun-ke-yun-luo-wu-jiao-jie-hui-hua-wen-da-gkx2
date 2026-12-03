from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole

MEASURE = 'handoff_level'


def words(handbook_row, field, default=None):
    supplied = handbook_row.get(field, [] if default is None else default)
    return tuple(sorted({key(reviewed_hours_value, field) for reviewed_hours_value in many(supplied, field, 64)}))


@dataclass(frozen=True)
class RouteHandbooksEntry:
    clause_ref: str
    handbook_title: str
    original_paragraph: str
    source: str
    route_district: str
    handoff_kind: str
    subject_tags: tuple[str, ...]
    permitted_route_roles: tuple[str, ...]
    published_from: int
    retired_at: int
    processing_places: int
    sensitivity_level: float
    default_review_hours: float
    verified_quality: float
    edition_flags: tuple[str, ...]
    handbook_family: str

    @classmethod
    def read(cls, raw):
        handbook_row = as_object(raw, 'catalog entry')
        opens = whole(handbook_row.get('opens'), 'opens')
        closes = whole(handbook_row.get('closes'), 'closes')
        if closes <= opens:
            raise Problem('invalid_window', 'entry closes must be after opens')
        return cls(
            clause_ref=key(handbook_row.get('identifier'), 'identifier'), handbook_title=key(handbook_row.get('title'), 'title', 240),
            original_paragraph=key(handbook_row.get('detail'), 'detail', 3000), source=key(handbook_row.get('source'), 'source'),
            route_district=key(handbook_row.get('district'), 'district'), handoff_kind=key(handbook_row.get('category'), 'category'),
            subject_tags=words(handbook_row, 'tags'), permitted_route_roles=words(handbook_row, 'audience', ['public']),
            published_from=opens, retired_at=closes, processing_places=whole(handbook_row.get('capacity'), 'capacity', 0, 1_000_000),
            sensitivity_level=number(handbook_row.get(MEASURE), MEASURE), default_review_hours=number(handbook_row.get('fallback'), 'fallback'),
            verified_quality=number(handbook_row.get('quality'), 'quality', 0.0, 1.0), edition_flags=words(handbook_row, 'flags'),
            handbook_family=key(handbook_row.get('partner', handbook_row.get('source')), 'partner'),
        )

    @classmethod
    def from_snapshot(cls, handbook_row):
        return cls(**(handbook_row | {field: tuple(handbook_row[field]) for field in ('subject_tags', 'permitted_route_roles', 'edition_flags')}))


@dataclass(frozen=True)
class RouteHandbooksChange:
    row: int
    clause_ref: str
    sequence: int
    entry: RouteHandbooksEntry | None
