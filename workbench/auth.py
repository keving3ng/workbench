import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from email.message import Message
from typing import Protocol
from weakref import WeakKeyDictionary

from workbench.actors import HUMAN_ACTOR, SIGNED_OUT_ACTOR, agent_actor, require_browser_origin
from workbench.errors import Problem

ID_SEGMENT_INDEX = 2
PASSWORD_HASH_PARTS = 4

AUTH_MODES = ('off', 'warn', 'enforce')
AUTH_MODE_ENV = 'WORKBENCH_AUTH_MODE'
DEFAULT_AUTH_MODE = 'off'
PASSWORD_HASH_ENV = 'WORKBENCH_ADMIN_PASSWORD_HASH'
COOKIE_SECURE_ENV = 'COOKIE_SECURE'

LOGGER = logging.getLogger(__name__)
TOKEN_PREFIX = 'wbt_'
TOKEN_BYTES = 32
TOKEN_SCOPES = ('exact', 'prefix')
TOKEN_CAPABILITIES = (
    'workbench_write', 'boardroom_write', 'boardroom_approve', 'boardroom_sync', 'heartbeat_check', 'question_confirm',
)
PREFIX_SEPARATOR = '-'
TOKEN_ID_BYTES = 8
TOKEN_LAST_USED_RESOLUTION_SECONDS = 60
LAST_USED_BUSY_TIMEOUT_MS = 100
DATABASE_BUSY_TIMEOUT_MS = 15000
AGENT_NAME_LIMIT = 120
TOKEN_LABEL_LIMIT = 200
UNAUTHENTICATED_WRITE_ROWS_LIMIT = 1000
ROUTE_TEMPLATE_LIMIT = 120
PENDING_REQUESTS: WeakKeyDictionary = WeakKeyDictionary()
PENDING_REQUESTS_LOCK = threading.Lock()

SESSION_COOKIE = 'wb_session'
HOST_ONLY_PREFIX = '__Host-'
SESSION_BYTES = 32
SESSION_TTL_SECONDS = 30 * 86400

PASSWORD_SCHEME = 'pbkdf2_sha256'
PASSWORD_ITERATIONS = 600_000
PASSWORD_SALT_BYTES = 16
PASSWORD_MIN_LENGTH = 12
LOGIN_FAILURE_DELAY_SECONDS = 1.0
LOGIN_QUEUE_TIMEOUT_SECONDS = 5.0
LOGIN_FAILURE_WINDOW_SECONDS = 60.0
LOGIN_FAILURE_CAP = 30
LOGIN_FREE_FAILURES = 3
LOGIN_OVERFLOW_CAP = 10
TRUSTED_PROXY_ENV = 'WORKBENCH_TRUSTED_PROXY'
IPV6_VERSION = 6
IPV6_DEVICE_PREFIX = 64


class AuthBackingStore(Protocol):
    def connect(self) -> sqlite3.Connection: ...

    def transaction(self) -> AbstractContextManager[sqlite3.Connection]: ...

    event: Callable[[sqlite3.Connection, str | None, str | None, str, str, str], int]


@dataclass(frozen=True)
class AuthSettings:
    mode: str = DEFAULT_AUTH_MODE
    password_hash: str = ''
    cookie_secure: bool = False
    trusted_proxies: tuple[str, ...] = ()

    @property
    def login_configured(self) -> bool:
        return bool(self.password_hash)


@dataclass(frozen=True)
class Identity:
    actor: str
    authenticated: bool
    human_session: bool
    token: dict | None = None


def settings_from_environment(environ: Mapping[str, str] | None = None) -> AuthSettings:
    environ = os.environ if environ is None else environ
    mode = (environ.get(AUTH_MODE_ENV) or DEFAULT_AUTH_MODE).strip().lower()
    if mode not in AUTH_MODES:
        raise ValueError(f'{AUTH_MODE_ENV} must be one of {", ".join(AUTH_MODES)}')
    password_hash = (environ.get(PASSWORD_HASH_ENV) or '').strip()
    if password_hash and not is_password_hash(password_hash):
        print(f'auth: {PASSWORD_HASH_ENV} is malformed; web login is disabled', flush=True)
        password_hash = ''
    return AuthSettings(mode=mode, password_hash=password_hash, cookie_secure=environ.get(COOKIE_SECURE_ENV) == '1',
                        trusted_proxies=trusted_proxies_from(environ))


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def hash_password(password: str, iterations: int = PASSWORD_ITERATIONS) -> str:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f'Password must have at least {PASSWORD_MIN_LENGTH} characters')
    salt = secrets.token_bytes(PASSWORD_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, iterations)
    return f'{PASSWORD_SCHEME}${iterations}${_b64(salt)}${_b64(digest)}'


def is_password_hash(encoded: str) -> bool:
    parts = encoded.split('$')
    return len(parts) == PASSWORD_HASH_PARTS and parts[0] == PASSWORD_SCHEME and parts[1].isdigit() and all(parts[2:])


def verify_password(password: str, encoded: str) -> bool:
    if not is_password_hash(encoded):
        return False
    _, iterations, salt, expected = encoded.split('$')
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), _unb64(salt), int(iterations))
    return hmac.compare_digest(_b64(digest), expected)


class LoginGate:
    def __init__(
        self,
        failure_delay: float = LOGIN_FAILURE_DELAY_SECONDS,
        queue_timeout: float = LOGIN_QUEUE_TIMEOUT_SECONDS,
    ) -> None:
        self.failure_delay = failure_delay
        self.queue_timeout = queue_timeout
        self.lock = threading.Lock()
        self.known_lock = threading.Lock()
        self.known_failures: dict[str, list[float]] = {}
        self.lanes_lock = threading.Lock()
        self.lanes: dict[str, tuple[threading.Lock, int]] = {}
        self.failures: dict[str, list[float]] = {}
        self.overflow: list[float] = []

    def verify(self, password: str, encoded: str, client: str = '', known: bool = False) -> bool:
        with self._lane(client) as lane, self._turn(lane):
            with self._turn(self.known_lock if known else self.lock):
                recent = self._admit_known(client) if known else self._admit_new(client)
                failures = self.known_failures if known else self.failures
                accepted = isinstance(password, str) and verify_password(password, encoded)
                if accepted:
                    failures.pop(client, None)
                else:
                    failures[client] = [*recent, time.monotonic()]
            if not accepted:
                time.sleep(self.failure_delay)
            return accepted

    def _admit_known(self, client: str) -> list[float]:
        self.known_failures = recent_failures(self.known_failures)
        own = self.known_failures.get(client, [])
        if len(own) >= LOGIN_FAILURE_CAP:
            raise too_many_wrong_passwords()
        return own

    def _admit_new(self, client: str) -> list[float]:
        now = time.monotonic()
        self.failures = recent_failures(self.failures)
        self.overflow = [at for at in self.overflow if at > now - LOGIN_FAILURE_WINDOW_SECONDS]
        own = self.failures.get(client, [])
        if sum(len(times) for times in self.failures.values()) < LOGIN_FAILURE_CAP:
            return own
        if len(own) >= LOGIN_FREE_FAILURES or len(self.overflow) >= LOGIN_OVERFLOW_CAP:
            raise too_many_wrong_passwords()
        self.overflow.append(now)
        return own

    @contextmanager
    def _turn(self, lock: threading.Lock) -> Iterator[None]:
        if not lock.acquire(timeout=self.queue_timeout):
            raise Problem(429, 'Sign-in is busy; try again in a moment', 'login_busy')
        try:
            yield
        finally:
            lock.release()

    @contextmanager
    def _lane(self, client: str) -> Iterator[threading.Lock]:
        with self.lanes_lock:
            lane, waiting = self.lanes.get(client) or (threading.Lock(), 0)
            self.lanes[client] = (lane, waiting + 1)
        try:
            yield lane
        finally:
            with self.lanes_lock:
                waiting = self.lanes[client][1] - 1
                if waiting:
                    self.lanes[client] = (lane, waiting)
                else:
                    del self.lanes[client]


LOGIN_GATE = LoginGate()


def recent_failures(failures: dict[str, list[float]]) -> dict[str, list[float]]:
    since = time.monotonic() - LOGIN_FAILURE_WINDOW_SECONDS
    kept = {name: [at for at in times if at > since] for name, times in failures.items()}
    return {name: times for name, times in kept.items() if times}


def too_many_wrong_passwords() -> Problem:
    return Problem(429, 'Too many wrong passwords; try again in a minute', 'login_throttled')


def device_mark(password_hash: str, client: str) -> str:
    return hmac.new(password_hash.encode(), client.encode(), hashlib.sha256).hexdigest()


def secret_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def plain_address(value: str) -> str:
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return ''
    mapped = address.ipv4_mapped if address.version == IPV6_VERSION else None
    return str(mapped or address)


def device_group(address: str) -> str:
    parsed = ipaddress.ip_address(address)
    if parsed.version != IPV6_VERSION:
        return address
    return str(ipaddress.ip_network((int(parsed), IPV6_DEVICE_PREFIX), strict=False))


def client_address(headers: Message, peer: str, trusted_proxies: tuple[str, ...]) -> str:
    seen = plain_address(peer)
    forwarded = ','.join(headers.get_all('X-Forwarded-For') or [])
    if seen in trusted_proxies:
        seen = plain_address(forwarded.rsplit(',', 1)[-1]) or seen
    elif forwarded:
        LOGGER.warning('X-Forwarded-For ignored: %s is not named in %s', seen or peer, TRUSTED_PROXY_ENV)
    return device_group(seen) if seen else peer


def trusted_proxies_from(environ: Mapping[str, str]) -> tuple[str, ...]:
    named = environ.get(TRUSTED_PROXY_ENV) or ''
    proxies = [plain_address(value) for value in named.split(',') if value.strip()]
    if not all(proxies):
        LOGGER.warning('%s has a value that is not an IP address: %s', TRUSTED_PROXY_ENV, named)
    return tuple(proxy for proxy in proxies if proxy)


def bearer_token(headers: Mapping[str, str]) -> str:
    value = (headers.get('Authorization') or '').strip()
    scheme, _, credential = value.partition(' ')
    return credential.strip() if scheme.lower() == 'bearer' else ''


def session_cookie_name(settings: AuthSettings) -> str:
    return HOST_ONLY_PREFIX + SESSION_COOKIE if settings.cookie_secure else SESSION_COOKIE


def session_cookie(headers: Mapping[str, str], settings: AuthSettings) -> str:
    expected = session_cookie_name(settings)
    for part in (headers.get('Cookie') or '').split(';'):
        name, _, value = part.strip().partition('=')
        if name == expected:
            return value.strip()
    return ''


def session_cookie_header(value: str, settings: AuthSettings, max_age: int = SESSION_TTL_SECONDS) -> str:
    secure = '; Secure' if settings.cookie_secure else ''
    return f'{session_cookie_name(settings)}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict{secure}'


def exact_token_agent(token: dict | None) -> str | None:
    if token is None or token.get('scope') != 'exact':
        return None
    return token['agent']


def token_allows(token: dict, claimed: str) -> bool:
    if not claimed or claimed == token['agent']:
        return True
    return token['scope'] == 'prefix' and claimed.startswith(token['agent'] + PREFIX_SEPARATOR)


def validate_agent_name(name: str | None) -> str:
    name = (name or '').strip()
    if not name or len(name) > AGENT_NAME_LIMIT or any(c.isspace() for c in name):
        raise Problem(400, 'agent must be a non-empty name without spaces')
    if name.lower() == HUMAN_ACTOR:
        raise Problem(400, "Tokens cannot be issued for 'human'; Kevin signs in to the web UI instead")
    return name


class AuthStore:
    def __init__(self, store: AuthBackingStore) -> None:
        self.store = store

    def mint_token(self, data: dict, actor: str) -> dict:
        agent = validate_agent_name(data.get('agent'))
        scope = data.get('scope', 'exact')
        if scope not in TOKEN_SCOPES:
            raise Problem(400, f'scope must be one of {", ".join(TOKEN_SCOPES)}')
        label = data.get('label', '')
        if not isinstance(label, str) or len(label) > TOKEN_LABEL_LIMIT:
            raise Problem(400, 'label must be a short string')
        capabilities = checked_capabilities(data.get('capabilities'))
        raw = TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)
        token_id = 'tok_' + secrets.token_hex(TOKEN_ID_BYTES)
        now = time.time()
        with self.store.transaction() as db:
            db.execute(
                'INSERT INTO agent_tokens(id,agent,scope,label,token_hash,created_by,created_at,capabilities)'
                ' VALUES(?,?,?,?,?,?,?,?)',
                (token_id, agent, scope, label, secret_digest(raw), actor, now, capabilities),
            )
            self.store.event(db, None, None, 'auth_token_minted', actor, _event_body(token_id, agent, scope, label))
            row = self._token(db, token_id)
        return {**row, 'token': raw}

    def revoke_token(self, token_id: str, actor: str) -> dict:
        with self.store.transaction() as db:
            row = self._token(db, token_id)
            if row['revoked_at'] is None:
                db.execute(
                    'UPDATE agent_tokens SET revoked_at=?,revoked_by=? WHERE id=?', (time.time(), actor, token_id)
                )
                self.store.event(
                    db,
                    None,
                    None,
                    'auth_token_revoked',
                    actor,
                    _event_body(token_id, row['agent'], row['scope'], row['label']),
                )
            return self._token(db, token_id)

    def list_tokens(self) -> list:
        with self.store.connect() as db:
            return [self._public(row) for row in db.execute('SELECT * FROM agent_tokens ORDER BY created_at')]

    def lookup_token(self, raw: str) -> dict | None:
        if not raw.startswith(TOKEN_PREFIX):
            return None
        with self.store.connect() as db:
            row = db.execute(
                'SELECT * FROM agent_tokens WHERE token_hash=? AND revoked_at IS NULL', (secret_digest(raw),)
            ).fetchone()
            if row is None:
                return None
            now = time.time()
            if row['last_used_at'] is None or now - row['last_used_at'] > TOKEN_LAST_USED_RESOLUTION_SECONDS:
                self._save_last_used(db, row['id'], now)
            return self._public(row)

    @staticmethod
    def _save_last_used(db: sqlite3.Connection, token_id: str, now: float) -> None:
        db.execute(f'PRAGMA busy_timeout={LAST_USED_BUSY_TIMEOUT_MS}')
        try:
            db.execute('UPDATE agent_tokens SET last_used_at=? WHERE id=?', (now, token_id))
            db.commit()
        except sqlite3.OperationalError as error:
            db.rollback()
            LOGGER.info('skipped saving last-used time for a token; database busy: %s', error)
        finally:
            db.execute(f'PRAGMA busy_timeout={DATABASE_BUSY_TIMEOUT_MS}')

    def signed_in_before(self, device: str) -> bool:
        with self.store.connect() as db:
            return db.execute(
                "SELECT 1 FROM events WHERE kind='auth_login' AND json_extract(body,'$.device')=?", (device,)
            ).fetchone() is not None

    def create_session(self, password_hash: str, device: str = '') -> str:
        raw = secrets.token_urlsafe(SESSION_BYTES)
        now = time.time()
        with self.store.transaction() as db:
            db.execute('DELETE FROM human_sessions WHERE expires_at<?', (now,))
            db.execute(
                'INSERT INTO human_sessions(session_hash,credential_digest,created_at,expires_at) VALUES(?,?,?,?)',
                (secret_digest(raw), secret_digest(password_hash), now, now + SESSION_TTL_SECONDS),
            )
            self.store.event(db, None, None, 'auth_login', HUMAN_ACTOR, json.dumps({'device': device}))
        return raw

    def session_valid(self, raw: str, password_hash: str) -> bool:
        if not raw or not password_hash:
            return False
        with self.store.connect() as db:
            row = db.execute(
                'SELECT credential_digest,expires_at FROM human_sessions WHERE session_hash=?', (secret_digest(raw),)
            ).fetchone()
        return (row is not None and row['expires_at'] > time.time()
                and hmac.compare_digest(row['credential_digest'], secret_digest(password_hash)))

    def end_all_sessions(self) -> None:
        with self.store.transaction() as db:
            db.execute('DELETE FROM human_sessions')
            self.store.event(db, None, None, 'auth_signed_out_everywhere', HUMAN_ACTOR, '{}')

    def end_session(self, raw: str) -> None:
        if not raw:
            return
        with self.store.transaction() as db:
            db.execute('DELETE FROM human_sessions WHERE session_hash=?', (secret_digest(raw),))

    def record_cutover(self, mode: str) -> float:
        if mode != 'enforce':
            raise ValueError('The cutover is recorded only in enforce mode')
        with self.store.transaction() as db:
            row = db.execute('SELECT authenticated_since FROM auth_cutover WHERE id=1').fetchone()
            if row is not None:
                return row['authenticated_since']
            now = time.time()
            db.execute('INSERT INTO auth_cutover(id,authenticated_since,mode) VALUES(1,?,?)', (now, mode))
            self.store.event(
                db, None, None, 'auth_cutover', 'workbench', json.dumps({'authenticated_since': now, 'mode': mode})
            )
            return now

    def authenticated_since(self) -> float | None:
        with self.store.connect() as db:
            row = db.execute('SELECT authenticated_since FROM auth_cutover WHERE id=1').fetchone()
        return row['authenticated_since'] if row is not None else None

    def record_request_identity(self, authenticated: bool) -> None:
        day = time.strftime('%Y-%m-%d', time.gmtime())
        with PENDING_REQUESTS_LOCK:
            pending = PENDING_REQUESTS.setdefault(self.store, {})
            pending[day, authenticated] = pending.get((day, authenticated), 0) + 1

    def flush_request_counts(self) -> None:
        with PENDING_REQUESTS_LOCK:
            pending = PENDING_REQUESTS.pop(self.store, {})
        if not pending:
            return
        try:
            with self.store.transaction() as db:
                db.executemany(
                    '''INSERT INTO request_auth_daily(day,authenticated,unauthenticated) VALUES(?,?,?)
                       ON CONFLICT(day) DO UPDATE SET authenticated=authenticated+excluded.authenticated,
                       unauthenticated=unauthenticated+excluded.unauthenticated''',
                    [(day, count if authenticated else 0, 0 if authenticated else count)
                     for (day, authenticated), count in pending.items()],
                )
        except BaseException:
            with PENDING_REQUESTS_LOCK:
                current = PENDING_REQUESTS.setdefault(self.store, {})
                for key, count in pending.items():
                    current[key] = current.get(key, 0) + count
            raise

    def auth_coverage_daily(self) -> list:
        self.flush_request_counts()
        with self.store.connect() as db:
            rows = [dict(row) for row in db.execute('SELECT * FROM request_auth_daily ORDER BY day')]
        for row in rows:
            total = row['authenticated'] + row['unauthenticated']
            row['coverage_pct'] = round(100 * row['authenticated'] / total, 1) if total else None
        return rows

    def record_unauthenticated_write(self, actor: str, method: str, route: str) -> None:
        now = time.time()
        route = route[:ROUTE_TEMPLATE_LIMIT]
        with self.store.transaction() as db:
            full = (
                db.execute('SELECT count(*) FROM unauthenticated_writes').fetchone()[0]
                >= UNAUTHENTICATED_WRITE_ROWS_LIMIT
            )
            if full:
                db.execute(
                    'UPDATE unauthenticated_writes SET count=count+1,last_seen=? WHERE actor=? AND method=? AND '
                    'route=?',
                    (now, actor, method, route),
                )
                return
            db.execute(
                '''INSERT INTO unauthenticated_writes(actor,method,route,count,first_seen,last_seen) VALUES(?,?,?,1,?,?)
                          ON CONFLICT(actor,method,route) DO UPDATE SET count=count+1,last_seen=excluded.last_seen''',
                (actor, method, route, now, now),
            )

    def unauthenticated_writes(self) -> list:
        with self.store.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM unauthenticated_writes ORDER BY last_seen DESC')]

    def _token(self, db: sqlite3.Connection, token_id: str) -> dict:
        row = db.execute('SELECT * FROM agent_tokens WHERE id=?', (token_id,)).fetchone()
        if row is None:
            raise Problem(404, 'Token not found')
        return self._public(row)

    @staticmethod
    def _public(row: sqlite3.Row) -> dict:
        item = dict(row)
        item.pop('token_hash')
        item['capabilities'] = json.loads(item['capabilities']) if item.get('capabilities') is not None else None
        return item


def with_default_grant(data: dict) -> dict:
    if data.get('capabilities') is None:
        return {**data, 'capabilities': []}
    return data


def checked_capabilities(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise Problem(400, 'capabilities must be a list of names')
    unknown = sorted(set(value) - set(TOKEN_CAPABILITIES))
    if unknown:
        raise Problem(400, f'Unknown capabilities: {", ".join(unknown)}')
    if {'question_confirm', 'boardroom_approve'} <= set(value):
        raise Problem(400, 'question_confirm and boardroom_approve cannot be granted to the same token')
    return json.dumps(sorted(set(value)))


def _event_body(token_id: str, agent: str, scope: str, label: str) -> str:
    return json.dumps({'token_id': token_id, 'agent': agent, 'scope': scope, 'label': label})


FULL_STATUS_AGENTS = frozenset({'claude-mac', 'codex-mac'})


def token_status_for(identity: Identity, tokens: list[dict], unauthenticated_writes: list[dict]) -> dict:
    if identity.human_session:
        return {'items': tokens, 'unauthenticated_writes': unauthenticated_writes, 'scope': 'all'}
    token = identity.token
    if token is None:
        raise Problem(401, 'Send an agent token or sign in to read token status', 'login_required')
    if token['scope'] == 'exact' and token['agent'] in FULL_STATUS_AGENTS:
        return {'items': tokens, 'unauthenticated_writes': unauthenticated_writes, 'scope': 'all'}
    own_tokens = [row for row in tokens if row['agent'] == token['agent']]
    own_writes = [
        row for row in unauthenticated_writes if row['actor'] != HUMAN_ACTOR and token_allows(token, row['actor'])
    ]
    return {'items': own_tokens, 'unauthenticated_writes': own_writes, 'scope': 'own'}


def route_template(path: str) -> str:
    parts = path.strip('/').split('/')
    return '/' + '/'.join('{id}' if index == ID_SEGMENT_INDEX else part for index, part in enumerate(parts))


READ_METHODS = ('GET', 'HEAD')


def identify(headers: Mapping[str, str], method: str, settings: AuthSettings, auth: AuthStore) -> Identity:
    is_write = method not in READ_METHODS
    claimed = (headers.get('X-Agent') or '').strip()
    raw_token = bearer_token(headers)
    if raw_token:
        token = auth.lookup_token(raw_token)
        if token is not None:
            return _token_identity(token, claimed, is_write)
        if is_write and settings.mode == 'enforce':
            raise Problem(401, 'Bearer token is unknown or revoked; ask Kevin for a Workbench token', 'invalid_token')
    if not claimed:
        return _browser_identity(headers, is_write, settings, auth)
    actor = agent_actor(claimed)
    if is_write and settings.mode == 'enforce':
        raise Problem(
            401,
            'Workbench writes need a bearer token: set WORKBENCH_TOKEN_FILE (see docs/agents.md, Authentication)',
            'token_required',
        )
    return Identity(actor=actor, authenticated=False, human_session=False)


def _token_identity(token: dict, claimed: str, is_write: bool) -> Identity:
    if not token_allows(token, claimed):
        raise Problem(
            403, f"This token belongs to '{token['agent']}' and cannot act as X-Agent '{claimed}'", 'agent_mismatch'
        )
    if is_write and token.get('capabilities') == []:
        raise Problem(
            403,
            'This agent has no Workbench write access yet. Ask Kevin to grant it '
            '(workbench_write or a named capability); reads still work.',
            'write_access_required',
        )
    return Identity(actor=claimed or token['agent'], authenticated=True, human_session=False, token=token)


def _browser_identity(headers: Mapping[str, str], is_write: bool, settings: AuthSettings, auth: AuthStore) -> Identity:
    if is_write:
        require_browser_origin(headers)
    if settings.login_configured and auth.session_valid(session_cookie(headers, settings), settings.password_hash):
        return Identity(actor=HUMAN_ACTOR, authenticated=True, human_session=True)
    if is_write and settings.mode == 'enforce':
        raise Problem(401, 'Sign in to Workbench to make changes', 'login_required')
    return Identity(actor=SIGNED_OUT_ACTOR, authenticated=False, human_session=False)
