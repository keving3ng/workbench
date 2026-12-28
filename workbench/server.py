import argparse
import base64
import functools
import gzip
import hashlib
import json
import logging
import mimetypes
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from workbench import okr_collector, routes
from workbench.actors import require_own_origin
from workbench.auth import (
    LOGIN_GATE,
    READ_METHODS,
    AuthSettings,
    AuthStore,
    client_address,
    device_mark,
    exact_token_agent,
    identify,
    route_template,
    session_cookie,
    session_cookie_header,
    settings_from_environment,
    token_status_for,
    with_default_grant,
)
from workbench.errors import Problem, string
from workbench.report_cache import FRESH_SECONDS, keep_warm
from workbench.restarts import RestartWatch, host_boot_time
from workbench.search_repair import repair_search_index_at_startup
from workbench.store import LEASE_REQUEUE_GRACE_SECONDS, Store

REVOKE_PATH_PARTS = 5
LISTEN_BACKLOG = 128
FINISHED_CHECK_SECONDS = 86400.0

LOG = logging.getLogger('workbench.server')
LOG_TRACEBACKS = os.getenv('WORKBENCH_LOG_TRACEBACKS', '').strip().lower() in ('1', 'true', 'yes')
LOG_FIELD_LIMIT = 160
STATIC = Path(__file__).parent / 'static'
STATIC_FILES = {
    '/': 'index.html',
    '/boardroom/asks': 'asks.html',
    '/switch-labels': 'switch-labels.html',
    '/switch-labels.css': 'switch-labels.css',
    '/switch-labels.js': 'switch-labels.js',
    '/okr': 'okr.html',
    '/okr.json': 'okr.json',
    '/okr.css': 'okr.css',
    '/okr.js': 'okr.js',
    '/okr/dashboard': 'okr_dashboard.html',
    '/okr_dashboard.css': 'okr_dashboard.css',
    '/okr_dashboard.js': 'okr_dashboard.js',
    '/okr_graph.js': 'okr_graph.js',
    '/okr_spend.css': 'okr_spend.css',
    '/okr_spend.js': 'okr_spend.js',
    '/roadmap': 'roadmap.html',
    '/roadmap.css': 'roadmap.css',
    '/roadmap.js': 'roadmap.js',
    '/asks.css': 'asks.css',
    '/asks.js': 'asks.js',
    '/app.js': 'app.js',
    '/boot.js': 'boot.js',
    '/milestonesummary.js': 'milestonesummary.js',
    '/dependencytree.js': 'dependencytree.js',
    '/milestonepage.js': 'milestonepage.js',
    '/milestonelist.js': 'milestonelist.js',
    '/navigation.js': 'navigation.js',
    '/blockers.js': 'blockers.js',
    '/editlock.js': 'editlock.js',
    '/blockedsections.js': 'blockedsections.js',
    '/diffview.js': 'diffview.js',
    '/recovery.js': 'recovery.js',
    '/closedone.js': 'closedone.js',
    '/reviewdecision.js': 'reviewdecision.js',
    '/labels.js': 'labels.js',
    '/dialogs.js': 'dialogs.js',
    '/refresh.js': 'refresh.js',
    '/taskgroups.js': 'taskgroups.js',
    '/reviewtext.js': 'reviewtext.js',
    '/reviewlayout.js': 'reviewlayout.js',
    '/reviewcard.js': 'reviewcard.js',
    '/youractions.js': 'youractions.js',
    '/taskforms.js': 'taskforms.js',
    '/taskrow.js': 'taskrow.js',
    '/projectlist.js': 'projectlist.js',
    '/audit.js': 'audit.js',
    '/tokenstatus.js': 'tokenstatus.js',
    '/omnibox.js': 'omnibox.js',
    '/links.js': 'links.js',
    '/pictures.js': 'pictures.js',
    '/dashboard.js': 'dashboard.js',
    '/schedulerule.js': 'schedulerule.js',
    '/connection.js': 'connection.js',
    '/style.css': 'style.css',
    '/favicon.svg': 'favicon.svg',
    '/favicon.ico': 'favicon.ico',
    '/icon.png': 'icon.png',
}
STATIC_TYPES = {'favicon.svg': 'image/svg+xml', 'favicon.ico': 'image/x-icon', 'icon.png': 'image/png'}

CONTENT_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
    "frame-ancestors 'none'"
)
BOOT_TAG = b'<script src="/boot.js"></script>'
COMPRESSIBLE_TYPES = ('application/json', 'text/', 'image/svg+xml')
COMPRESS_FROM_BYTES = 1024
JSON_LEVEL = 1
STATIC_LEVEL = 9

_STATIC_DIGESTS: dict[str, tuple[tuple[int, int], str, bytes]] = {}


def canonical_parts(raw_path: str) -> list[str]:
    parts = [unquote(part) for part in raw_path.strip('/').split('/')]
    if any(part in ('', '.', '..') or '/' in part or '\\' in part or '\x00' in part for part in parts):
        raise Problem(400, 'Invalid path')
    return parts


def static_digest(name: str) -> tuple[str, bytes]:
    path = STATIC / name
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
    cached = _STATIC_DIGESTS.get(name)
    if cached is not None and cached[0] == key:
        return cached[1], cached[2]
    body = path.read_bytes()
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    _STATIC_DIGESTS[name] = (key, etag, body)
    return etag, body


@functools.lru_cache(maxsize=128)
def gzipped_static(body: bytes) -> bytes:
    return gzip.compress(body, STATIC_LEVEL)


def compressed(body: bytes, content_type: str, accepted: str) -> tuple[bytes, dict]:
    if len(body) < COMPRESS_FROM_BYTES or not content_type.startswith(COMPRESSIBLE_TYPES):
        return body, {}
    choices = {name.strip(): weight.replace(' ', '') for name, _, weight in
               (token.partition(';') for token in accepted.split(','))}
    if choices.get('gzip', 'q=0').rstrip('0.') == 'q=':
        return body, {'Vary': 'Accept-Encoding'}
    packed = gzip.compress(body, JSON_LEVEL) if content_type == 'application/json' else gzipped_static(body)
    return packed, {'Vary': 'Accept-Encoding', 'Content-Encoding': 'gzip'}


def home_page() -> tuple[str, bytes, str]:
    page_etag, page = static_digest('index.html')
    boot_etag, boot = static_digest('boot.js')
    etag = f'"{page_etag[1:17]}{boot_etag[1:17]}"'
    digest = base64.b64encode(hashlib.sha256(boot).digest()).decode()
    policy = CONTENT_POLICY.replace("script-src 'self'", f"script-src 'self' 'sha256-{digest}'")
    return etag, page.replace(BOOT_TAG, b'<script>' + boot + b'</script>'), policy


class Handler(BaseHTTPRequestHandler):
    server_version = 'Workbench/1'

    def log_message(self, fmt: str, *args: object) -> None:
        print(fmt % args, flush=True)

    def log_request(self, code: object = '-', size: object = '-') -> None:
        pass

    def log_error(self, fmt: str, *args: object) -> None:
        self.log_message('%s %s', self.address_string(), 'rejected malformed request')

    def log_finished(self, started: float) -> None:
        identity = getattr(self, 'identity', None)
        actor = log_field(identity.actor) if identity else '-'
        if identity and not identity.authenticated:
            actor += ' (unauthenticated)'
        self.log_message(
            '%s %s %s %s %dms %sB actor=%s',
            self.address_string(),
            log_field(self.command),
            log_field(log_route(self.command, urlsplit(self.path).path)),
            getattr(self, 'response_status', '-'),
            round((time.monotonic() - started) * 1000),
            getattr(self, 'response_bytes', '-'),
            actor,
        )

    def send(
        self, status: int, data: object, content_type: str = 'application/json', headers: dict | None = None
    ) -> None:
        body = json.dumps(data).encode() if content_type == 'application/json' else data
        request_headers = getattr(self, 'headers', None)
        accepted = request_headers.get('Accept-Encoding', '') if request_headers else ''
        body, encoding = compressed(body, content_type, accepted)
        self.send_response(status)
        for k, v in encoding.items():
            self.send_header(k, v)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        if 'Cache-Control' not in (headers or {}):
            self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        if 'Content-Security-Policy' not in (headers or {}):
            self.send_header('Content-Security-Policy', CONTENT_POLICY)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.response_status, self.response_bytes = status, len(body)
        self.wfile.write(body)

    def body(self, maximum: int = 2 * 1024 * 1024) -> dict:
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= maximum:
                raise Problem(400, 'JSON body required; request exceeds the permitted size')
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeError) as parse_error:
            raise Problem(400, 'Body must be a JSON object') from parse_error

    def auth_settings(self) -> AuthSettings:
        return getattr(self.server, 'auth_settings', None) or AuthSettings()

    def authorize(self, path: str) -> None:
        settings = self.auth_settings()
        auth = AuthStore(self.server.store)
        self.identity = identify(self.headers, self.command, settings, auth)
        auth.record_request_identity(self.identity.authenticated)
        if self.command not in ('GET', 'HEAD') and not self.identity.authenticated and settings.mode == 'warn':
            auth.record_unauthenticated_write(self.identity.actor, self.command, route_template(path))

    def handle_auth(self, path: str, method: str) -> bool:
        auth = AuthStore(self.server.store)
        if self.handle_auth_public(path, method, auth):
            return True
        if not path.startswith('/api/auth/'):
            return False
        self.authorize(path)
        if self.capabilities() is not None and not self.reads_identity_only():
            raise Problem(403, 'This token cannot use this endpoint', 'capability_denied')
        if self.handle_auth_identity(path, method, auth):
            return True
        if not self.identity.human_session:
            raise Problem(401, 'Sign in to Workbench to manage tokens', 'login_required')
        if self.handle_auth_admin(path, method, auth):
            return True
        raise Problem(404, 'Endpoint not found')

    def handle_auth_public(self, path: str, method: str, auth: AuthStore) -> bool:
        settings = self.auth_settings()
        if path == '/api/auth/login' and method == 'POST':
            if not settings.login_configured:
                raise Problem(503, 'Web sign-in is not configured on this server', 'login_not_configured')
            client = client_address(self.headers, self.client_address[0], settings.trusted_proxies)
            device = device_mark(settings.password_hash, client)
            known = auth.signed_in_before(device)
            if not LOGIN_GATE.verify(self.body().get('password'), settings.password_hash, client, known):
                raise Problem(401, 'Wrong password', 'login_failed')
            session = auth.create_session(settings.password_hash, device)
            self.send(200, {'signed_in': True}, headers={'Set-Cookie': session_cookie_header(session, settings)})
            return True
        if path == '/api/auth/logout' and method == 'POST':
            auth.end_session(session_cookie(self.headers, settings))
            self.send(200, {'signed_in': False}, headers={'Set-Cookie': session_cookie_header('', settings, max_age=0)})
            return True
        if path == '/api/auth/info' and method == 'GET':
            self.send(
                200,
                {
                    'mode': settings.mode,
                    'login_configured': settings.login_configured,
                    'authenticated_since': auth.authenticated_since(),
                    'address_seen': client_address(self.headers, self.client_address[0], settings.trusted_proxies),
                },
            )
            return True
        return False

    def handle_auth_identity(self, path: str, method: str, auth: AuthStore) -> bool:
        settings = self.auth_settings()
        if path == '/api/auth/session' and method == 'GET':
            identity = self.identity
            self.send(
                200,
                {
                    'actor': identity.actor,
                    'authenticated': identity.authenticated,
                    'signed_in': identity.human_session,
                    'mode': settings.mode,
                    'login_configured': settings.login_configured,
                },
            )
            return True
        if path == '/api/auth/tokens' and method == 'GET':
            self.send(200, token_status_for(self.identity, auth.list_tokens(), auth.unauthenticated_writes()))
            return True
        return False

    def handle_auth_admin(self, path: str, method: str, auth: AuthStore) -> bool:
        settings = self.auth_settings()
        parts = path.strip('/').split('/')
        if path == '/api/auth/sign-out-everywhere' and method == 'POST':
            auth.end_all_sessions()
            self.send(200, {'signed_in': False}, headers={'Set-Cookie': session_cookie_header('', settings, max_age=0)})
            return True
        if path == '/api/auth/tokens' and method == 'POST':
            self.send(201, auth.mint_token(with_default_grant(self.body()), self.identity.actor))
            return True
        if (
            len(parts) == REVOKE_PATH_PARTS
            and parts[:3] == ['api', 'auth', 'tokens']
            and parts[4] == 'revoke'
            and method == 'POST'
        ):
            self.send(200, auth.revoke_token(parts[3], self.identity.actor))
            return True
        return False

    def handle_request(self) -> None:
        started = time.monotonic()
        try:
            self.answer_request()
        finally:
            self.log_finished(started)

    def answer_request(self) -> None:
        try:
            self.route_request()
        except Problem as error:
            self.send(
                error.status, {'error': error.message, **({'code': error.code} if error.code else {}), **error.details}
            )
        except (ConnectionError, BrokenPipeError):
            pass
        except Exception as error:
            LOG.error(
                'Request failed: %s %s %s',
                type(error).__name__,
                self.command,
                route_template(urlsplit(self.path).path),
                exc_info=LOG_TRACEBACKS,
            )
            self.send(500, {'error': 'Internal error; inspect service logs'})

    def route_request(self) -> None:
        raw_path = urlsplit(self.path).path.rstrip('/') or '/'
        require_own_origin(self.headers, self.command)
        if self.command == 'GET' and raw_path in ('/healthz', '/readyz'):
            return self.send_health()
        if self.command == 'GET' and raw_path != '/api' and not raw_path.startswith('/api/'):
            return self.send_static(raw_path)
        parts = canonical_parts(raw_path)
        path = '/' + '/'.join(parts)
        if self.handle_auth(path, self.command):
            return None
        self.authorize(path)
        response = routes.handle(self.command, parts, self.route_context())
        self.send(response.status, response.data, response.content_type, response.headers)

    def send_health(self) -> None:
        with self.server.store.connect() as db:
            db.execute('SELECT 1').fetchone()
        restart_watch = getattr(self.server, 'restart_watch', None)
        if restart_watch is not None:
            restart_watch.healthy(time.time())
        self.send(200, {'status': 'ok', 'service': 'workbench', 'version': 1})

    def send_static(self, path: str) -> None:
        name = STATIC_FILES.get(path)
        if not name:
            raise Problem(404, 'Not found')
        mime = STATIC_TYPES.get(name) or mimetypes.guess_type(name)[0] or 'text/plain'
        if mime == 'application/json':
            mime = 'application/json; charset=utf-8'
        if name in STATIC_TYPES:
            self.send(200, (STATIC / name).read_bytes(), mime, {'Cache-Control': 'public, max-age=86400'})
            return
        headers = {'Cache-Control': 'no-cache'}
        if name == 'index.html':
            etag, body, headers['Content-Security-Policy'] = home_page()
        else:
            etag, body = static_digest(name)
        headers['ETag'] = etag
        if etag in [tag.strip() for tag in self.headers.get('If-None-Match', '').split(',')]:
            self.send(304, b'', mime, headers)
            return
        self.send(200, body, mime, headers)

    def has_body(self) -> bool:
        try:
            return int(self.headers.get('Content-Length', '0') or '0') > 0
        except ValueError as parse_error:
            raise Problem(400, 'Content-Length must be a whole number') from parse_error

    def reads_identity_only(self) -> bool:
        return self.capabilities() == () and self.command in READ_METHODS

    def capabilities(self) -> tuple | None:
        token = self.identity.token
        if not token or token.get('capabilities') is None:
            return None
        return tuple(token['capabilities'])

    def route_context(self) -> routes.RouteContext:
        return routes.RouteContext(
            store=self.server.store,
            actor=string({'actor': self.identity.actor}, 'actor', required=True, limit=120),
            query={k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()},
            read_body=self.body,
            has_body=self.has_body,
            token=self.headers.get('X-Claim-Token', ''),
            bearer_id=self.identity.token['id'] if self.identity.token else '',
            bearer_agent=self.identity.token['agent'] if self.identity.token else '',
            authenticated=self.identity.authenticated,
            verified_agent=exact_token_agent(self.identity.token),
            capabilities=self.capabilities(),
            human_session=self.identity.human_session,
            auth_mode=self.auth_settings().mode,
        )

    do_GET = do_POST = do_PATCH = do_DELETE = handle_request


def log_route(method: str, path: str) -> str:
    path = path.rstrip('/') or '/'
    parts = path.strip('/').split('/')
    found = routes.resolve(method, parts)
    if found:
        return '/' + '/'.join(found[0].pattern)
    if path.startswith('/api/auth/'):
        return '/' + '/'.join('{id}' if index == REVOKE_PATH_PARTS - 2 else part for index, part in enumerate(parts))
    if path in STATIC_FILES or path in ('/healthz', '/readyz'):
        return path
    return route_template(path)


def log_field(value: str) -> str:
    cleaned = ''.join(c if c.isprintable() and not c.isspace() else '?' for c in value or '-')
    return cleaned[:LOG_FIELD_LIMIT]


class ScheduleTicker:
    name = 'workbench-scheduler'

    def __init__(self, store: Store, interval: float = 30.0) -> None:
        self.store = store
        self.interval = max(0.05, float(interval))
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, name=self.name, daemon=True)

    def start(self) -> 'ScheduleTicker':
        if not self._thread.is_alive():
            self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                if not self.store.frozen():
                    self.tick()
            except Exception as error:
                LOG.error('%s tick error: %s: %s', self.name, type(error).__name__, error, exc_info=LOG_TRACEBACKS)
            self._stop_event.wait(self.interval)

    def tick(self) -> None:
        self.store.tick_schedules()
        AuthStore(self.store).flush_request_counts()


class LeaseSweeper(ScheduleTicker):
    name = 'workbench-lease-sweep'

    def __init__(
            self, store: Store, interval: float = 900.0, grace_seconds: float = LEASE_REQUEUE_GRACE_SECONDS
    ) -> None:
        super().__init__(store, interval)
        self.grace_seconds = grace_seconds
        self.finished_checked_at = 0.0

    def tick(self) -> None:
        for item in self.store.requeue_expired_claims(grace_seconds=self.grace_seconds):
            LOG.info('Requeued %s: lease of %s expired', item['id'], item['old_owner'])
        for ask_id in self.store.withdraw_stale_questions():
            LOG.info('Question %s withdrawn: nobody confirmed it', ask_id)
        for ask_id in self.store.take_lapsed_recommendations():
            LOG.info('Question %s unanswered: took its recommendation', ask_id)
        for item in self.store.expire_blocks():
            LOG.info('Block on %s expired (%s, to %s, expiry %s)', item['id'], item['result'], item['to'],
                     item['expiry'])
        for item in self.store.report_stale_waits():
            LOG.info('Stale wait on %s: %s', item['id'], item['reason'])
        for item in self.store.return_due_results():
            LOG.info('Results due on %s: back to %s for %s', item['id'], item['to'], item['owner'])
        if time.time() - self.finished_checked_at >= FINISHED_CHECK_SECONDS:
            found = self.store.probably_finished()
            self.finished_checked_at = found['checked_at']
            if found['count']:
                LOG.info('%d open tickets look finished: %s', found['count'],
                         ', '.join(item['id'] for item in found['items'][:20]))


def start_schedule_ticker(store: Store, interval: float | None = None) -> ScheduleTicker:
    tick_seconds = float(os.getenv('SCHEDULE_TICK_SECONDS', '30')) if interval is None else float(interval)
    return ScheduleTicker(store, interval=tick_seconds).start()


def start_lease_sweeper(store: Store) -> LeaseSweeper:
    interval = float(os.getenv('LEASE_SWEEP_SECONDS', '900'))
    grace = float(os.getenv('LEASE_REQUEUE_GRACE_SECONDS', str(LEASE_REQUEUE_GRACE_SECONDS)))
    return LeaseSweeper(store, interval=interval, grace_seconds=grace).start()


class WorkbenchServer(ThreadingHTTPServer):
    request_queue_size = LISTEN_BACKLOG


def main() -> None:
    process_started_at = time.time()
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default=os.getenv('HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.getenv('PORT', '8402')))
    args = parser.parse_args()
    data = Path(os.getenv('DATA_DIR', './data'))
    data.mkdir(parents=True, exist_ok=True)
    server = WorkbenchServer((args.host, args.port), Handler)
    server.store = Store(data / 'workbench.db')
    repair_search_index_at_startup(server.store)
    server.restart_watch = RestartWatch(server.store, process_started_at, host_boot_time())
    server.auth_settings = settings_from_environment()
    if server.auth_settings.mode == 'enforce':
        AuthStore(server.store).record_cutover(server.auth_settings.mode)
    server.ticker = start_schedule_ticker(server.store)
    server.lease_sweeper = start_lease_sweeper(server.store)
    server.okr_collector = okr_collector.start(server.store)
    server.store.report_cache.fresh_seconds = FRESH_SECONDS
    server.report_warmer = keep_warm(functools.partial(routes.warm_reports, server.store))
    print(
        f'Workbench listening on http://{args.host}:{args.port}; auth mode {server.auth_settings.mode}; '
        f'web login {"configured" if server.auth_settings.login_configured else "not configured"}',
        flush=True,
    )
    server.serve_forever()


if __name__ == '__main__':
    main()
