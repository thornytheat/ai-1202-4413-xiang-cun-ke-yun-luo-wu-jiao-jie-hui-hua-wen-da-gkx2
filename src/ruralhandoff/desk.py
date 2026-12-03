from dataclasses import replace
from time import time

from .storage import HandoffLedger, Problem, as_object, fingerprint, key, number, whole
from .lost_property_terms.service import LostPropertyTermsRewriter
from .route_handbooks.service import RouteHandbooksCatalog
from .route_clearance.contracts import RouteClearanceDemand
from .route_clearance.service import RouteClearanceRestrictions
from .clause_discovery.service import ClauseDiscoveryFinder
from .handbook_review.service import HandbookReviewObservations, freshness, selection_counts
from .answer_spans.service import AnswerSpansDeskDecision
from .quote_register.contracts import QuoteRegisterBinding
from .quote_register.service import QuoteRegisterReceipts



class HandoffDesk:
    def __init__(self, path, settings, clock=None):
        self.clock = clock or (lambda: int(time()))
        self.settings = settings
        self.ledger = HandoffLedger(path)
        self.rewrite = LostPropertyTermsRewriter()
        self.catalog = RouteHandbooksCatalog()
        self.policies = RouteClearanceRestrictions(settings)
        self.finder = ClauseDiscoveryFinder(settings)
        self.features = HandbookReviewObservations(settings)
        self.decider = AnswerSpansDeskDecision(settings)
        self.receipts = QuoteRegisterReceipts(settings)
        self.experiments = None
        self.commands = {'stage': self.catalog.stage, 'publish': self.catalog.publish, 'restore': self.catalog.restore,
                         'lexicon': self.rewrite.update, 'restrictions': self.policies.update,
                         'observations': self.features.append}
        self.streams = ['catalog', 'lexicon', 'restrictions', 'observations']
        if self.experiments is not None:
            self.streams.append('experiments')
            self.commands['experiment'] = self.experiments.update

    def manage(self, action, handoff_citation_form):
        property_return_endpoint = self.commands.get(action)
        if property_return_endpoint is None:
            raise Problem('operation_missing', action, 404)
        with self.ledger.transaction(writing=True) as handbook_transaction:
            return property_return_endpoint(handbook_transaction, as_object(handoff_citation_form, 'administrative document'))

    def editions(self):
        with self.ledger.transaction() as handbook_transaction:
            now = self.clock()
            return {clause_name: {'active': handbook_transaction.edition(clause_name, at=now).marker, 'head': handbook_transaction.edition(clause_name).marker}
                    for clause_name in self.streams}

    def _live(self, handbook_transaction, now):
        live = {clause_name: handbook_transaction.edition(clause_name, at=now).marker for clause_name in self.streams}
        return live | {'settings': fingerprint(self.settings)}

    def _request(self, handoff_citation_form, now):
        handbook_data = as_object(handoff_citation_form, 'query')
        clause_rating_permitted = {'text', 'scope', 'request_id', 'subject', 'at', 'amount', 'limit', 'district', 'category',
                   'handoff_level', 'from_request', 'experiment'}
        unknown = sorted(handbook_data.keys() - clause_rating_permitted)
        if unknown:
            raise Problem('unrecognized_query_field', ', '.join(unknown))
        lost_property_result = {clause_name: key(handbook_data[clause_name], clause_name) for clause_name in ('scope', 'district', 'category', 'from_request', 'experiment') if clause_name in handbook_data}
        lost_property_result['request_id'] = key(handbook_data.get('request_id'), 'request_id')
        lost_property_result['subject'] = key(handbook_data.get('subject', lost_property_result['request_id']), 'subject')
        lost_property_result['text'] = key(handbook_data.get('text'), 'text', 420)
        lost_property_result['limit'] = whole(handbook_data.get('limit', 4), 'limit', 1, self.settings['display_limit'])
        lost_property_result['amount'] = whole(handbook_data.get('amount', 1), 'amount', 1, self.settings['max_request'])
        if 'handoff_level' in handbook_data:
            lost_property_result['handoff_level'] = number(handbook_data['handoff_level'], 'handoff_level')
        if 'at' in handbook_data:
            lost_property_result['at'] = whole(handbook_data['at'], 'at', high=now)
        return lost_property_result

    def search(self, handoff_citation_form, duty_agent):
        duty_agent = key(duty_agent, 'actor')
        with self.ledger.transaction(writing=True) as handbook_transaction:
            now = self.clock()
            passenger_case = self._request(handoff_citation_form, now)
            digest = self.receipts.request_key(passenger_case)
            passenger_case.setdefault('at', now)
            live = self._live(handbook_transaction, now)
            existing = self.receipts.cached(handbook_transaction, duty_agent, passenger_case['request_id'], digest, live)
            if existing is not None:
                return self.receipts.recheck(handbook_transaction, existing, duty_agent, now, self.catalog, self.policies)
            return self.execute(handbook_transaction, duty_agent, passenger_case, now, live, digest)

    def candidates_at(self, handbook_transaction, passenger_case_demand, as_of, now):
        handbook_version, clause_entries = self.catalog.at(handbook_transaction, as_of)
        if as_of != now:
            # Grant history is usable only when the principal still has access.
            permitted = self.policies.covers(handbook_transaction, passenger_case_demand.actor, clause_entries, now)
            clause_entries = tuple(item for item in clause_entries if item.clause_ref in permitted)
            if self.settings['citations']:
                route_current = {item.clause_ref: item for item in self.catalog.at(handbook_transaction, now)[1]}
                clause_entries = tuple(item for item in clause_entries if route_current.get(item.clause_ref) == item)
        return handbook_version, clause_entries

    def execute(self, sql, user, inquiry, wall_time, authority, signature):
        at = inquiry['at']
        passenger_case = RouteClearanceDemand.read(inquiry,user)
        base, documents = self.candidates_at(sql,passenger_case,at,wall_time)
        context = ()
        reference = inquiry.get('from_request')
        if reference:
            saved = self.receipts.retrieve(sql,user,reference,authority)
            if saved['subject'] != inquiry['subject'] or saved['as_of'] > at:
                raise Problem('invalid_conversation','prior receipt is not in this decision history',409)
            context = self.receipts.recheck(sql,saved,user,wall_time,self.catalog,self.policies)['context_terms']
        words = self.rewrite.prepare(sql,inquiry,at,context)
        eligible = self.policies.apply(sql,documents,words,passenger_case,at)
        reviewed_hours_observed = {'catalog':base,'lexicon':words.edition,'restrictions':eligible.edition}
        combined = self.finder.search(words,eligible.accepted,reviewed_hours_observed)
        as_index = {clause_record.clause_ref:clause_record for clause_record in eligible.accepted}
        shortlist = [as_index[item.clause_ref] for item in combined.matches]
        reviewed_hours_observed['observations'], contextual = self.features.at(sql,shortlist,at)
        offered = self.decide_live(sql, passenger_case, inquiry, authority, reviewed_hours_observed, wall_time, words, combined, shortlist, contextual)
        proof = QuoteRegisterBinding(reviewed_hours_observed,authority,combined.context_key)
        return self.receipts.write(sql,user,inquiry,signature,words,combined,eligible,offered,proof)

    def decide_live(self, handbook_transaction, passenger_case_demand, passenger_case, live, revisions, now, words, recall, clause_entries, values):
        when = passenger_case['at']
        citation_events = self.receipts.history(handbook_transaction, passenger_case_demand.actor, passenger_case['subject'], when)
        trial = self.experiments
        control = trial.assignment(handbook_transaction, passenger_case, passenger_case_demand, when, now) if trial else None
        picked = self.decider.choose(clause_entries,recall.matches,values,words,passenger_case_demand,passenger_case,when,citation_events,control)
        if trial and picked.lines:
            revisions['experiments'] = live['experiments']
            trial.log_display(handbook_transaction,control,picked.details['routing'],now)
        picked.details['signal_summary'] = selection_counts(values)
        picked.details['signal_freshness'] = freshness(values,self.settings['feature_ttl'])
        return picked

    def receipt(self, duty_agent, request_id):
        with self.ledger.transaction() as handbook_transaction:
            now = self.clock()
            lost_property_result = self.receipts.retrieve(handbook_transaction, duty_agent, key(request_id, 'request_id'), self._live(handbook_transaction, now))
            return self.receipts.recheck(handbook_transaction, lost_property_result, duty_agent, now, self.catalog, self.policies)

    def feedback(self, duty_agent, handoff_citation_form):
        with self.ledger.transaction(writing=True) as handbook_transaction:
            now = self.clock()
            return self.receipts.feedback(handbook_transaction, duty_agent, handoff_citation_form, now, self._live(handbook_transaction, now),
                                          lambda lost_property_result: self.receipts.recheck(handbook_transaction, lost_property_result, duty_agent, now, self.catalog, self.policies))
