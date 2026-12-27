import fcntl
import hashlib
import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DEFAULT_CACHE_DIRECTORY = Path('~/.config/keg/workbench-claims')
FILE_MODE = 0o600
DIRECTORY_MODE = 0o700
STALE_TOKEN_CODES = frozenset({'not_claimed', 'token_mismatch'})
HTTP_CONFLICT_PREFIX = 'HTTP 409: '
NAME_DIGEST_LENGTH = 12


def is_stale_token_error(error: Exception) -> bool:
    if getattr(error, 'code', '') in STALE_TOKEN_CODES:
        return True
    message = str(error)
    if not message.startswith(HTTP_CONFLICT_PREFIX):
        return False
    try:
        body = json.loads(message[len(HTTP_CONFLICT_PREFIX):])
    except ValueError:
        return False
    return isinstance(body, dict) and body.get('code') in STALE_TOKEN_CODES


def cache_file_stem(agent: str) -> str:
    safe_agent = re.sub(r'[^A-Za-z0-9._-]', '_', agent)
    if safe_agent and safe_agent == agent:
        return safe_agent
    digest = hashlib.sha256(agent.encode()).hexdigest()[:NAME_DIGEST_LENGTH]
    return f'{safe_agent or "agent"}~{digest}'


def cache_path_for(agent: str) -> Path:
    override = os.getenv('WORKBENCH_CLAIM_CACHE')
    if override:
        base = Path(override).expanduser()
        return base.with_name(f'{base.stem}.{cache_file_stem(agent)}{base.suffix}')
    return DEFAULT_CACHE_DIRECTORY.expanduser() / f'{cache_file_stem(agent)}.json'


def write_private(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
    temporary = path.with_name(path.name + '.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(descriptor, 'w') as handle:
        json.dump(data, handle)
    os.chmod(temporary, FILE_MODE)
    os.replace(temporary, path)


@contextmanager
def locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
    descriptor = os.open(path.with_suffix('.lock'), os.O_WRONLY | os.O_CREAT, FILE_MODE)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def hand_over(own_cache: Path, to_owner: str, task_id: str, token: str | None) -> None:
    recipient = cache_path_for(to_owner)
    if token and to_owner and recipient != Path(own_cache):
        ClaimCache(recipient).remember(task_id, token)


class ClaimCache:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.tokens = self._load()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(k): v for k, v in data.items() if isinstance(v, str)}

    def get(self, task_id: str) -> str | None:
        return self.tokens.get(str(task_id).upper())

    def remember(self, task_id: str, token: str) -> None:
        with locked(self.path):
            self.tokens = self._load()
            self.tokens[str(task_id).upper()] = token
            write_private(self.path, self.tokens)

    def forget(self, task_id: str) -> None:
        with locked(self.path):
            self.tokens = self._load()
            if self.tokens.pop(str(task_id).upper(), None) is not None:
                write_private(self.path, self.tokens)
