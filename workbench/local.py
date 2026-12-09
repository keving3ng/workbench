"""Same agent operations against an explicitly selected local DB, without a server."""
from urllib.parse import parse_qs, unquote, urlsplit
from . import routes
from .actors import agent_actor
from .errors import Problem
from .store import Store

LOCAL_NOT_FOUND = 'Unsupported local agent operation'


def local_context(database, query, data, actor, token):
    body = data or {}
    return routes.RouteContext(
        store=Store(database),
        actor=actor,
        query=query,
        read_body=lambda maximum=None: body,
        has_body=lambda: bool(body),
        token=token,
    )


def dispatch(database, method, path, data, actor, token=''):
    actor = agent_actor(actor)
    url = urlsplit(path)
    parts = [unquote(part) for part in url.path.strip('/').split('/')]
    query = {key: values[-1] for key, values in parse_qs(url.query).items()}
    context = local_context(database, query, data, actor, token)
    try:
        return routes.handle(method, parts, context, local=True, not_found=LOCAL_NOT_FOUND).data
    except Problem as error:
        raise RuntimeError(f'HTTP {error.status}: {error.message}') from None
