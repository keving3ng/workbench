"""Per-agent claim-token cache shared by the MCP adapter and scripts/wb.py, so agents never copy claim tokens.

Tokens are kept in memory and in a 0600 JSON file keyed by task id. The file survives
adapter restarts and conversation compaction; the server remains the authority, so a
stale cached token is simply rejected.
"""
import fcntl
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


def is_stale_token_error(error: Exception) -> bool:
    """True when the server says the claim token we sent belongs to no current claim."""
    message = str(error)
    if not message.startswith(HTTP_CONFLICT_PREFIX):
        return False
    try:
        body = json.loads(message[len(HTTP_CONFLICT_PREFIX):])
    except ValueError:
        return False
    return isinstance(body, dict) and body.get('code') in STALE_TOKEN_CODES


def cache_path_for(agent: str) -> Path:
    """Return the cache file for one agent identity (WORKBENCH_CLAIM_CACHE overrides it)."""
    override = os.getenv('WORKBENCH_CLAIM_CACHE')
    if override:
        return Path(override).expanduser()
    safe_agent = re.sub(r'[^A-Za-z0-9._-]', '_', agent) or 'agent'
    return DEFAULT_CACHE_DIRECTORY.expanduser() / f'{safe_agent}.json'


def hand_over(own_cache: Path, to_owner: str, task_id: str, token: str | None) -> None:
    """After a transfer, file the recipient's new token in the recipient's cache (BENCH-139).

    A parent that takes a ticket back from one of its named lanes can then heartbeat, release or finish it
    under its own name. Skipped when WORKBENCH_CLAIM_CACHE pins every identity to the same file.
    """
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

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        temporary = self.path.with_suffix('.tmp')
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
        with os.fdopen(descriptor, 'w') as handle:
            json.dump(self.tokens, handle)
        os.chmod(temporary, FILE_MODE)
        os.replace(temporary, self.path)

    def get(self, task_id: str) -> str | None:
        return self.tokens.get(str(task_id).upper())

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold an exclusive lock so adapters sharing one agent name cannot overwrite each other (BENCH-120)."""
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        descriptor = os.open(self.path.with_suffix('.lock'), os.O_WRONLY | os.O_CREAT, FILE_MODE)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)

    def remember(self, task_id: str, token: str) -> None:
        with self._locked():
            self.tokens = self._load()
            self.tokens[str(task_id).upper()] = token
            self._save()

    def forget(self, task_id: str) -> None:
        with self._locked():
            self.tokens = self._load()
            if self.tokens.pop(str(task_id).upper(), None) is not None:
                self._save()
