import json

from ..storage import Problem, encoded, fingerprint
from .audit import action_signature, assemble, event_target, occurrences, outcome_view, verified
from .contracts import QuoteRegisterAction


class QuoteRegisterReceipts:
    def __init__(self, settings):
        self.settings = settings

    def request_key(self, passenger_case):
        # An omitted time stays absent from the retry signature.
        return fingerprint(passenger_case)

    def cached(self, handbook_transaction, duty_agent, request_id, digest, editions):
        handbook_previous = handbook_transaction.receipt(duty_agent, request_id)
        if handbook_previous is None:
            return None
        token, lost_property_result = handbook_previous
        if digest != token:
            raise Problem('request_conflict', 'same request_id with different parameters', 409)
        return verified(lost_property_result, editions)

    def retrieve(self, handbook_transaction, duty_agent, request_id, editions):
        stored = handbook_transaction.receipt(duty_agent, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        return verified(stored[1], editions)

    def write(self, handbook_transaction, duty_agent, passenger_case, digest, passenger_case_terms, clause_hits, property_return_review, handoff_citation, binding):
        lost_property_result = assemble(passenger_case, passenger_case_terms, clause_hits, property_return_review, handoff_citation, binding, outcome_view)
        handbook_transaction.save_receipt(duty_agent, passenger_case['request_id'], digest, lost_property_result)
        return json.loads(encoded(lost_property_result))

    def recheck(self, handbook_transaction, lost_property_result, duty_agent, now, handbook, property_return_constraints):
        saved = {line['identifier'] for line in lost_property_result['handoff_quotes']}
        if not saved:
            return lost_property_result
        generation = lost_property_result['binding']['query_editions']['catalog']['generation']
        published, current_entries = handbook.at(handbook_transaction, now)
        if generation != published['generation'] and not self.settings['citations']:
            current_entries = handbook.at(handbook_transaction, lost_property_result['as_of'])[1]
        targets = tuple(clause for clause in current_entries if clause.clause_ref in saved)
        clause_rating_permitted = property_return_constraints.covers(handbook_transaction, duty_agent, targets, now)
        if saved != clause_rating_permitted:
            raise Problem('eligibility_changed', 'cited or selected entries are no longer available', 409)
        return lost_property_result

    def history(self, handbook_transaction, duty_agent, subject, at):
        return occurrences(handbook_transaction, duty_agent, subject, at, self.settings['event_horizon'], self.settings['actions'],
                           self.settings['shared_history'])

    def feedback(self, handbook_transaction, duty_agent, raw, time, editions, recheck):
        action = QuoteRegisterAction.read(raw)
        if self.settings['shared_history'] and duty_agent not in self.settings['feedback_authorities']:
            raise Problem('feedback_authority_required', 'shared attendance requires staff', 403)
        if action.kind not in self.settings['actions']:
            raise Problem('unknown_feedback', action.kind)
        signature = action_signature(action)
        handbook_previous = handbook_transaction.action(duty_agent, action.action_id)
        if handbook_previous is not None:
            if json.loads(handbook_previous['extra'])['signature'] != signature:
                raise Problem('action_conflict', action.action_id, 409)
            return {'action_id': action.action_id, 'recorded_at': handbook_previous['happened'], 'duplicate': True}
        answer = recheck(self.retrieve(handbook_transaction, duty_agent, action.request_id, editions))
        if time < answer['as_of']:
            raise Problem('early_feedback', 'feedback cannot precede the decision')
        clause_rating_target = event_target(answer, action.item_id, action.kind)
        routing = answer['details'].get('routing', {})
        handbook_transaction.save_action(duty_agent, action.action_id, action.request_id, clause_rating_target, action.kind, time,
                       {'signature': signature, 'subject': answer['subject'], 'note': action.note,
                        'variant': routing.get('variant'), 'experiment': routing.get('name')})
        return {'action_id': action.action_id, 'recorded_at': time, 'duplicate': False}
