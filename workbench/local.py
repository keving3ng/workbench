import json
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qs, unquote, urlsplit

from workbench import routes
from workbench.actors import agent_actor
from workbench.errors import Problem
from workbench.store import Store

LOCAL_NOT_FOUND = 'Unsupported local agent operation'


class LocalRequestError(RuntimeError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def local_context(database: str | Path, query: dict, data: dict, actor: str, token: str) -> routes.RouteContext:
    body = data or {}
    return routes.RouteContext(
        store=Store(database),
        actor=actor,
        query=query,
        read_body=lambda maximum=None: body,
        has_body=lambda: bool(body),
        token=token,
    )


class LocalRequest(NamedTuple):
    method: str
    path: str
    data: dict


def dispatch_request(database: str | Path, request: LocalRequest, actor: str, token: str = '') -> object:
    actor = agent_actor(actor)
    url = urlsplit(request.path)
    parts = [unquote(part) for part in url.path.strip('/').split('/')]
    query = {key: values[-1] for key, values in parse_qs(url.query).items()}
    context = local_context(database, query, request.data, actor, token)
    try:
        return routes.handle(request.method, parts, context, local=True, not_found=LOCAL_NOT_FOUND).data
    except Problem as error:
        extra = {**({'code': error.code} if error.code else {}), **error.details}
        suffix = f' {json.dumps(extra)}' if extra else ''
        raise LocalRequestError(f'HTTP {error.status}: {error.message}{suffix}', error.code or '') from None


def dispatch(database: str | Path, method: str, path: str, data: dict, actor: str) -> object:
    return dispatch_request(database, LocalRequest(method, path, data), actor)
