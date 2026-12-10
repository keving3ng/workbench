"""Per-agent claim-token cache for the MCP adapter, so agents never need to copy claim tokens.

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

DEFAULT_CACHE_DIRECTORY = Path.home() / '.config' / 'keg' / 'workbench-claims'
FILE_MODE = 0o600
DIRECTORY_MODE = 0o700


def cache_path_for(agent: str) -> Path:
    """Return the cache file for one agent identity (WORKBENCH_CLAIM_CACHE overrides it)."""
    override = os.getenv('WORKBENCH_CLAIM_CACHE')
    if override:
        return Path(override).expanduser()
    safe_agent = re.sub(r'[^A-Za-z0-9._-]', '_', agent) or 'agent'
    return DEFAULT_CACHE_DIRECTORY / f'{safe_agent}.json'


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
