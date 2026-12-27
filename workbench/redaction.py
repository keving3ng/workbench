import re

from workbench.intake import SECRET_PATTERNS

REDACTED = '[redacted]'
MAX_DEPTH = 20
SECRET_KEY = re.compile(r'token|secret|passw|api[_-]?key|authorization|credential|cookie', re.I)
PRIVATE_KEY_BLOCK = re.compile(
    r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)', re.I | re.S
)
TOKEN_SHAPES = (
    PRIVATE_KEY_BLOCK,
    re.compile(r'(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{1,4096}\.[A-Za-z0-9_-]{1,16384}\.[A-Za-z0-9_-]*'),
    re.compile(r'(?<=authorization: )(?:basic|bearer|token)\s+[^\s"\',}]+', re.I),
    re.compile(r'\bbearer\s+[A-Za-z0-9._~+/=-]{8,}', re.I),
    re.compile(r'\bBasic\s+[A-Za-z0-9+/]{12,}={0,2}'),
    re.compile(r'AIza[0-9A-Za-z_-]{30,}'),
    re.compile(r'wbt_[A-Za-z0-9_-]{8,}'),
    re.compile(r'\bsk-[A-Za-z0-9_-]{20,}'),
    re.compile(r'(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]{0,42}[A-Z])(?=[A-Za-z0-9_-]{0,42}[a-z])'
               r'[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])'),
    re.compile(r'(?:token|secret|password|passwd|api[_-]?key)["\']?\s*[:=]\s*["\']?[^\s"\',}]{8,}', re.I),
    re.compile(r'(?<=://)[^/\s:@]+:[^/\s@]+(?=@)'),
    re.compile(r'(?<=[?&])(?:token|access_token|api_key|key|password|secret|auth|authorization)=[^&\s]+', re.I),
    *SECRET_PATTERNS,
)


def redact_text(value: str) -> str:
    for pattern in TOKEN_SHAPES:
        value = pattern.sub(REDACTED, value)
    return value


def redact(value: object, depth: int = 0) -> object:
    if depth > MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact(item, depth + 1) for item in value]
    if isinstance(value, dict):
        return {
            redact_text(str(key)): REDACTED if SECRET_KEY.search(str(key)) else redact(item, depth + 1)
            for key, item in value.items()
        }
    return value
