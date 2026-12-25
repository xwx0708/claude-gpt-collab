"""Best-effort secret filtering at the event boundary, before output is truncated."""
import re

MASK = "[REDACTED]"
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)
_TOKEN = re.compile(r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|xox[baprs]-[A-Za-z0-9-]{12,}|AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b")
_AUTH = re.compile(r"(?i)(\b(?:Bearer|Basic)\s+)[A-Za-z0-9._~+/=-]+")
_ASSIGNMENT = re.compile(
    r'''(?ix)(["']?(?:[\w-]*[_-])?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|password|passwd|secret|client[_-]?secret|authorization|cookie|set-cookie)["']?\s*(?:[:=]|\s)\s*)'''
    r'''("[^"\r\n]*"|'[^'\r\n]*'|[^\s,;\}\]&]+)'''
)
_URL_PASSWORD = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s/@:]+:)[^\s/@]+(@)", re.I)


def text(value):
    value = _PRIVATE_KEY.sub(MASK, str(value))
    value = _TOKEN.sub(MASK, value)
    value = _AUTH.sub(lambda m: m[1] + MASK, value)
    value = _ASSIGNMENT.sub(lambda m: m[0] if m[2].startswith(MASK.rstrip("]")) else m[1] + MASK, value)
    return _URL_PASSWORD.sub(lambda m: m[1] + MASK + m[2], value)


def data(value):
    if isinstance(value, str):
        return text(value)
    if isinstance(value, dict):
        return {k: MASK if re.fullmatch(r"(?i)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|passwd|secret|client[_-]?secret|authorization|cookie|set-cookie)", str(k))
                else data(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [data(v) for v in value]
    return value


def summary(value, limit=4000):
    safe = text(value or "")
    return safe if len(safe) <= limit else safe[:limit] + f"\n…（截断，共 {len(safe)} 字符）"
