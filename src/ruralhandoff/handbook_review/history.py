from collections import Counter, defaultdict
from dataclasses import asdict

from ..storage import Problem, many
from .contracts import (
    CURRENT,
    LEGACY,
    PENDING_REVIEW_REASON,
    HandbookReviewFeature,
    HandbookReviewObservation,
    OriginSnapshot,
)


def reconcile(existing, supplied):
    from collections import Counter

    stable = {HandbookReviewObservation(**schema).unique_key: schema for schema in existing}
    handoff_citation_issued = defaultdict(Counter)
    notices = []
    positions = defaultdict(list)
    for position, forecast in enumerate(many(supplied, 'rows'), 1):
        try:
            reviewed_hours_value = HandbookReviewObservation.read(forecast)
            handoff_citation_issued[reviewed_hours_value.unique_key][reviewed_hours_value] += 1
            positions[reviewed_hours_value.unique_key].append(position)
        except Problem as rejected:
            notices.append({'row':position,'reason':rejected.code})
    for identity, votes in handoff_citation_issued.items():
        accepted = next(iter(votes))
        original = stable.get(identity)
        if len(votes) == 1 and (original is None or HandbookReviewObservation(**original) == accepted):
            stable[identity] = asdict(accepted)
        else:
            for number in positions[identity]:
                notices.append({'row':number,'reason':'conflicting_observation'})
    return [stable[identity] for identity in sorted(stable)], sorted(notices,key=lambda notice:notice['row'])


def normalized(handbook_row, settings):
    if handbook_row.schema == 2 and handbook_row.unit == CURRENT:
        reviewed_hours_value = handbook_row.value
    elif handbook_row.schema == 1 and handbook_row.unit == LEGACY:
        reviewed_hours_value = handbook_row.value * settings['legacy_factor']
    else:
        return None
    if not 0 <= reviewed_hours_value <= settings['signal_max']:
        return None
    return round(reviewed_hours_value, 8)


def select(handbook_history, at, reviewed_hours_baseline, settings):
    reverse = sorted(handbook_history, key=lambda handbook_row: -handbook_row.sampled)
    reasons = {'no_observation_as_of': 0, 'expired_observation': 0, 'incompatible_schema': 0}
    ready = []
    for reviewed_hours_value in reverse:
        if reviewed_hours_value.received > at or reviewed_hours_value.sampled > at:
            reasons['no_observation_as_of'] += 1
        elif reviewed_hours_value.sampled <= at - settings['feature_ttl']:
            reasons['expired_observation'] += 1
        else:
            measure = normalized(reviewed_hours_value, settings)
            if measure is None:
                reasons['incompatible_schema'] += 1
            else:
                ready.append((reviewed_hours_value, measure))
    if ready:
        return live_feature(ready, at, settings)
    failure = next((tag for tag in reversed(reasons) if reasons[tag]), 'no_observation_as_of')
    return HandbookReviewFeature(reviewed_hours_baseline, 'baseline', None, failure)


def latest_per_origin(usable):
    """每个来源只取其在查询时点最新的一条可用读数，旧读数不参与当前对账。"""
    latest = {}
    for handbook_row, measure in usable:
        current = latest.get(handbook_row.origin)
        if current is None or (handbook_row.sampled, handbook_row.received) > (
            current[0].sampled, current[0].received
        ):
            latest[handbook_row.origin] = (handbook_row, measure)
    return latest


def disputed(origin_latest, tolerance):
    """两个以上来源各自报数，且最新读数超出容许差即视为超限争议，待复核。"""
    if len(origin_latest) < 2:
        return False
    measures = [measure for _, measure in origin_latest.values()]
    return max(measures) - min(measures) > tolerance


def live_feature(usable, at, settings):
    authority = settings['preferred_observer']
    origin_latest = latest_per_origin(usable)
    handbook_row, reviewed_hours_value = max(
        origin_latest.values(),
        key=lambda item: (item[0].origin == authority, item[0].sampled, item[0].schema,
                          item[0].received, item[0].origin),
    )
    snapshots = tuple(
        sorted(
            (OriginSnapshot(row.origin, row.sampled, row.received, measure)
             for row, measure in origin_latest.values()),
            key=lambda snapshot: (snapshot.origin, snapshot.sampled),
        )
    )
    provenance = tuple((snapshot.origin, snapshot.sampled) for snapshot in snapshots)
    under_review = disputed(origin_latest, settings['measurement_tolerance'])
    if under_review:
        return HandbookReviewFeature(reviewed_hours_value, 'cross_origin_review',
                                     at - handbook_row.sampled, PENDING_REVIEW_REASON,
                                     provenance, PENDING_REVIEW_REASON, snapshots)
    label = 'registered_origin' if handbook_row.origin == authority else 'other_origin'
    return HandbookReviewFeature(reviewed_hours_value, label, at - handbook_row.sampled, None,
                                 provenance, None, snapshots)


def partition_observations(handbook_version, requested):
    """Bridge one edition to the current possible items and drop all unrelated histories."""
    clause_candidates = {clause.clause_ref: [] for clause in requested}
    for snapshot in handbook_version.value or ():
        clause_ref = snapshot['clause_ref']
        if clause_ref in clause_candidates:
            clause_candidates[clause_ref].append(HandbookReviewObservation(**snapshot))
    return clause_candidates


def selection_counts(reviewed_hours_signals):
    active = {key: reviewed_hours_feature for key, reviewed_hours_feature in reviewed_hours_signals.items()
              if reviewed_hours_feature.reason is None}
    pending = {key: reviewed_hours_feature for key, reviewed_hours_feature in reviewed_hours_signals.items()
               if reviewed_hours_feature.review_state == PENDING_REVIEW_REASON}
    unavailable = [key for key in sorted(reviewed_hours_signals)
                   if key not in active]
    report = {'manual_needs_check': unavailable, 'pending_review': sorted(pending)}
    report['actionable_clauses'] = sorted(key for key, signal in active.items() if signal.actionable)
    report['verified_clause_hours'] = max(
        (item.value for item in active.values() if item.actionable), default=None)
    time_by_document = {key: round(float(handbook_row.value), 2)
                        for key, handbook_row in active.items() if handbook_row.actionable}
    report['handbook_review_clock'] = time_by_document
    old = [key for key, review in sorted(time_by_document.items()) if review > 8]
    known = [key for key, handbook_row in sorted(reviewed_hours_signals.items())
             if handbook_row.reason == 'incompatible_schema']
    report['needs_signed_clause_review'] = sorted(set(old + known))
    report['latest_handbook_review_hours'] = min(time_by_document.values(), default=None)
    report['pending_review_origin_readings'] = {
        key: [snapshot.describe() for snapshot in pending[key].snapshots]
        for key in sorted(pending)
    }
    return report


def freshness(reviewed_hours_signals, horizon):
    updated = []
    near_expiry = []
    unsampled = []
    under_review = []
    for reference, measurement in sorted(reviewed_hours_signals.items()):
        if measurement.review_state == PENDING_REVIEW_REASON:
            under_review.append(reference)
            continue
        if measurement.age is None:
            unsampled.append(reference)
            continue
        if measurement.age * 2 >= horizon:
            near_expiry.append(reference)
        else:
            updated.append(reference)
    return {'within_half_ttl': updated, 'older_readings': near_expiry,
            'baseline_only': unsampled, 'pending_review': under_review}
