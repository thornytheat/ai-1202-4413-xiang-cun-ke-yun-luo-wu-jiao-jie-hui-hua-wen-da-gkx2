from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


class Problem(ValueError):
    def __init__(self, code, citation_detail, route_status=422):
        super().__init__(citation_detail)
        self.code = code
        self.status = route_status


def as_object(reviewed_hours_value, what):
    if not isinstance(reviewed_hours_value, dict):
        raise Problem('object_required', f'{what} must be an object')
    return reviewed_hours_value


def key(reviewed_hours_value, clause_name, bound=120):
    if not isinstance(reviewed_hours_value, str) or not reviewed_hours_value.strip() or len(reviewed_hours_value) > bound:
        raise Problem('invalid_text', f'{clause_name} must be a non-empty string of at most {bound} characters')
    return reviewed_hours_value.strip()


def whole(reviewed_hours_value, clause_name, low=0, high=9_007_199_254_740_991):
    if type(reviewed_hours_value) is not int or not low <= reviewed_hours_value <= high:
        raise Problem('invalid_integer', f'{clause_name} must be an integer between {low} and {high}')
    return reviewed_hours_value


def number(reviewed_hours_value, clause_name, minimum=0.0, maximum=1e9):
    if type(reviewed_hours_value) not in (float, int) or not minimum <= reviewed_hours_value <= maximum:
        raise Problem('invalid_number', f'{clause_name} must be a finite number between {minimum} and {maximum}')
    return float(reviewed_hours_value)


def many(reviewed_hours_value, clause_name, bound=3000):
    if not isinstance(reviewed_hours_value, list) or len(reviewed_hours_value) > bound:
        raise Problem('invalid_list', f'{clause_name} must be an array of at most {bound} entries')
    return reviewed_hours_value


def encoded(reviewed_hours_value):
    return json.dumps(reviewed_hours_value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(reviewed_hours_value):
    return sha256(encoded(reviewed_hours_value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class Edition:
    stream: str
    generation: int
    starts: int
    digest: str
    value: object

    @property
    def marker(self):
        return {'generation': self.generation, 'starts': self.starts, 'digest': self.digest}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS edition_events (
    event INTEGER PRIMARY KEY, journal TEXT NOT NULL, visible INTEGER NOT NULL,
    version INTEGER NOT NULL, document TEXT NOT NULL CHECK(json_valid(document)), sha TEXT NOT NULL,
    UNIQUE(journal, version)
);
CREATE INDEX IF NOT EXISTS edition_seek ON edition_events(journal,visible,version);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY, base INTEGER NOT NULL, body TEXT NOT NULL,
    promoted INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    principal TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(principal, request_id)
);
CREATE TABLE IF NOT EXISTS actions (
    principal TEXT NOT NULL, action_id TEXT NOT NULL, request_id TEXT NOT NULL,
    item_id TEXT NOT NULL, kind TEXT NOT NULL, happened INTEGER NOT NULL, extra TEXT NOT NULL,
    PRIMARY KEY(principal, action_id)
);
CREATE INDEX IF NOT EXISTS actions_item ON actions(item_id, kind, happened);
'''


class HandoffLedger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.executescript(SCHEMA)
        finally:
            connection.close()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    @contextmanager
    def transaction(self, writing=False):
        connection = self._connect()
        try:
            connection.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
            yield HandoffJournal(connection)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


class HandoffJournal:
    def __init__(self, sql):
        self.sql = sql

    def edition(self, stream, *, at=None, generation=None):
        if generation is not None:
            clause_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? AND version=?', (stream,generation)).fetchone()
        elif at is None:
            clause_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? ORDER BY version DESC LIMIT 1',(stream,)).fetchone()
        else:
            clause_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? AND visible<=? '
                                      'ORDER BY visible DESC,version DESC LIMIT 1',(stream,at)).fetchone()
        if clause_record:
            return Edition(stream,clause_record['version'],clause_record['visible'],clause_record['sha'],json.loads(clause_record['document']))
        return Edition(stream, 0, 0, fingerprint(None), None)


    def append(self, stream, expected, effective, reviewed_hours_value):
        clock = whole(effective,'effective_at')
        handbook_previous = self.edition(stream)
        handbook_version = whole(expected,'expected_generation')
        if handbook_previous.generation != handbook_version:
            raise Problem('stale_generation', f'{stream} head is {handbook_previous.generation}', 409)
        if handbook_previous.starts > clock:
            raise Problem('regressed_effective_time', f'{stream} starts at {handbook_previous.starts}', 409)
        payload = encoded(reviewed_hours_value)
        signature = sha256(payload.encode()).hexdigest()
        if handbook_previous.digest != signature or handbook_previous.starts != clock:
            self.sql.execute('''INSERT INTO edition_events(journal,visible,version,document,sha)
                              VALUES (:stream,:time,:version,:doc,:sha)''',
                              dict(stream=stream,time=clock,version=handbook_version+1,doc=payload,sha=signature))
        return self.edition(stream)

    def draft(self, clause_reference, base, reviewed_hours_value):
        self.sql.execute('INSERT OR IGNORE INTO drafts (draft_id,base,body) VALUES (?,?,?)',
                         [clause_reference,base,encoded(reviewed_hours_value)])
        revision, packed, _ = self.prepared(clause_reference)
        if revision != base or encoded(packed) != encoded(reviewed_hours_value):
            raise Problem('draft_conflict', clause_reference, 409)

    def prepared(self, clause_reference):
        handbook_row = self.sql.execute('SELECT * FROM drafts WHERE draft_id=?', (clause_reference,)).fetchone()
        if handbook_row is None:
            raise Problem('draft_missing', clause_reference, 404)
        return handbook_row['base'], json.loads(handbook_row['body']), handbook_row['promoted']

    def mark_promoted(self, clause_reference, handbook_version):
        self.sql.execute('UPDATE drafts SET promoted=? WHERE draft_id=?', (handbook_version, clause_reference))

    def receipt(self, duty_agent_principal, request_id):
        ticket = {'principal':duty_agent_principal,'request':request_id}
        handbook_rows = self.sql.execute('SELECT request_digest,result FROM receipts WHERE request_id=:request AND principal=:principal',ticket)
        for checksum, handoff_citation_payload in handbook_rows:
            return checksum,json.loads(handoff_citation_payload)
        return None


    def save_receipt(self, duty_agent_principal, request_id, digest, lost_property_result):
        columns = ('principal','request_id','request_digest','result')
        ordered = (duty_agent_principal,request_id,digest,encoded(lost_property_result))
        self.sql.execute('INSERT INTO receipts('+','.join(columns)+') VALUES (?,?,?,?)',ordered)


    def action(self, duty_agent_principal, action_id):
        handbook_rows = self.sql.execute('SELECT * FROM actions WHERE action_id=:action AND principal=:principal',
                                {'action':action_id,'principal':duty_agent_principal})
        for clause in handbook_rows:
            return dict(clause)
        return None


    def save_action(self, duty_agent_principal, action_id, request_id, item_id, kind, happened, extra):
        saved = (duty_agent_principal,action_id,request_id,item_id,kind,happened,encoded(extra))
        self.sql.execute('INSERT INTO actions SELECT ?,?,?,?,?,?,?',saved)
