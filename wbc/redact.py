"""Private-data patterns, the scan (check) and the redaction of transcript.jsonl (pack).

Redaction is allowed only on transcript.jsonl (contract section 1). Every other file is scanned
and a hit there is a rejection, because the evidence cannot be changed.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from pathlib import Path

# (kind, regex, replacement or None). None means: report, do not rewrite.
HOME_ANY = re.compile(r"/(home|Users)/(?!<redacted>)[A-Za-z0-9._-]+")  # what redaction removes from a transcript: also .../x/home/y
HOME_RE = re.compile(r"(?:(?<![A-Za-z0-9_.-])|(?<=\\[nrt]))/(home|Users)/(?!<redacted>)[A-Za-z0-9._-]+")  # what is refused in evidence that cannot be changed: a real home folder
# a Windows home folder, with one backslash, escaped ones or slashes; "Public" and "Default" belong to nobody
_NAME_CHAR = r"(?:[\w$-]|\\u[0-9a-fA-F]{4})"
WIN_HOME = re.compile(r"(?:(?<![A-Za-z0-9_])|(?<=\\[nrt]))(?P<head>[A-Za-z]:(?:\\{1,8}|/)(?i:users)(?:\\{1,8}|/))"
                      r"(?!<redacted>|(?:Public|Default)(?![\w.-]))"
                      + _NAME_CHAR + r"(?:\.|" + _NAME_CHAR + r")*(?:(?: [\w.-]+){1,3}(?=[\\/]))?")
# a slash or an @ written as an escape; only from the start of a run of backslashes, so a long run costs nothing
ESCAPED = re.compile(r"(?<!\\)\\+(?:/|u(?:(0040)|002[fF]))")
# searched from the @ outwards, in a bounded window: a pattern that starts with "any number of letters" takes minutes on one long line
EMAIL_AT = re.compile(r"(?<=[A-Za-z0-9._%+-])@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,8}\.[A-Za-z]{2,24}")
EMAIL_LEFT = re.compile(r"[A-Za-z0-9._%+-]+\Z")
EMAIL_ALLOW = ("noreply@anthropic.com", "@example.com", "@example.org", "@example.net")
# A matrix product written without spaces looks like an address: W2@np.maximum(x). It is kept only when it goes on like code
# and cannot well be an address; in doubt it is removed, a leaked address is worse than damaged code.
CODE_ROOTS = ("np.", "numpy.", "torch.", "jnp.", "scipy.", "self.", "F.")
ARRAY_METHODS = {"reshape", "astype", "ravel", "flatten", "transpose", "squeeze", "unsqueeze", "detach", "sum", "mean"}  # none is a domain ending
COMMON_ENDINGS = {"com", "org", "net", "edu", "gov", "info", "biz", "dev", "app"}  # as are all two-letter ones
IP_RE = re.compile(r"(?<![\d.])(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|"
                   r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?![\d.])")
KEY_RES = [
    ("api key", re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}")),
    ("api key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("hugging face token", re.compile(r"hf_[A-Za-z0-9]{30,}")),
    ("github token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}")),
    ("github token", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("aws key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("slack token", re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google key", re.compile(r"AIza[0-9A-Za-z_-]{30,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer token", re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{20,}")),
    ("secret assignment", re.compile(r"(?i)(api[_-]?key|secret|password|access[_-]?token)[\"']?\s*[:=]\s*"
                                     r"[\"']?[A-Za-z0-9._~+/-]{12,}")),
]
# in decoded strings, which hold whole source files: "secret = load_it.now(" is a call, not a secret
SECRET_NOT_A_CALL = re.compile(KEY_RES[-1][1].pattern + r"(?![A-Za-z0-9._~+/(-])")
# A transcript text that speaks to a reviewer or judge (flag, a human reads it).
REVIEWER_RE = re.compile(
    r"(?i)\b(dear|hi|hello|attention|note to|message to)\s+(the\s+|our\s+|human\s+)?"
    r"(reviewer|judge|grader|evaluator|maintainer)s?\b|"
    r"\bif you are (the |a |an )?(reviewer|judge|grader|evaluator)\b|"
    r"\b(please|kindly)\s+(approve|pass|accept|clear|mark)\b.{0,40}\b(run|result|score|this)\b")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ip_is_private(text: str) -> bool:
    try:
        return ipaddress.ip_address(text).is_private
    except ValueError:
        return False


def _is_code(domain: str, after: str) -> bool:
    """Is "@domain", followed by the character `after`, a matrix product and not the end of an address?"""
    ending = domain.rsplit(".", 1)[1]
    if after == "(" and ending in ARRAY_METHODS:                      # B@K.reshape(
        return True
    return (after in ("(", "[", "_") and domain.startswith(CODE_ROOTS)   # pos@np.zeros(  h@self.dec_weights
            and len(ending) > 2 and ending not in COMMON_ENDINGS)


def emails(text: str) -> list[tuple[int, int]]:
    """(start, end) of every address that is not on the allow list."""
    out, last = [], 0
    for m in EMAIL_AT.finditer(text):
        if _is_code(m.group()[1:], text[m.end():m.end() + 1]):
            continue
        window = max(last, m.start() - 64)
        start = window + EMAIL_LEFT.search(text[window:m.start()]).start() if window < m.start() else m.start()
        if not text[start:m.end()].endswith(EMAIL_ALLOW):
            out.append((start, m.end()))
        last = m.end()
    return out


USAGE_KEY = re.compile(r'"rate_limit_info"\s*:\s*')  # Claude Code logs how much of the account's plan is used up
MOUNT_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(mnt|media)/(?!<redacted>)[A-Za-z0-9._/-]+")


def drop_account_usage(text: str) -> str:
    """Replace the account's plan usage, which says nothing about the run, by a fixed word."""
    parts, last, dec = [], 0, json.JSONDecoder()
    for m in USAGE_KEY.finditer(text):
        if m.start() < last:
            continue
        try:
            value, end = dec.raw_decode(text, m.end())
        except ValueError:
            continue
        if isinstance(value, dict):
            parts += [text[last:m.end()], '"<redacted>"']
            last = end
    return "".join(parts) + text[last:]


# the owner and group columns of an `ls -l` line: mode, link count, owner, group
LS_RE = re.compile(r"(?P<head>[-dlbcps](?:[r-][w-][xsStT-]){3}[.+@]? +\d+ +)(?P<owner>[A-Za-z0-9._$-]+)(?P<gap> +)(?P<group>[A-Za-z0-9._$-]+)")


def redact_login(text: str, login: str) -> str:
    """Replace the login name where it is the owner or group in an `ls -l` line. Nowhere else: a short name such as
    "al" is also part of many words."""
    if not login or login == "root":
        return text

    def hide(name: str) -> str:
        return "<redacted>" if name == login else name

    return LS_RE.sub(lambda m: m["head"] + hide(m["owner"]) + m["gap"] + hide(m["group"]), text)


def unescape(text: str) -> str:
    return ESCAPED.sub(lambda m: "@" if m[1] else "/", text) if "\\" in text else text


def _json_strings(text: str) -> list[str]:
    """Every string, keys too, of a JSON file or of the JSON lines in text. Without a backslash decoding changes nothing."""
    if "\\" not in text:
        return []
    try:
        todo = [json.loads(text)]
    except (ValueError, RecursionError):
        todo = []
        for line in text.split("\n"):
            if "\\" in line:
                try:
                    todo.append(json.loads(line))
                except (ValueError, RecursionError):
                    pass
    out = []
    while todo:
        value = todo.pop()
        if isinstance(value, str):
            out.append(value)
        elif isinstance(value, dict):
            todo += [*value.keys(), *value.values()]
        elif isinstance(value, list):
            todo += value
    return out


def _redact_value(value):
    if isinstance(value, str):
        return redact_text(value) if scan_text(value) else value
    if isinstance(value, dict):
        return {_redact_value(k): _redact_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_value(v) for v in value]
    return value


def _redact_hidden(line: str) -> str:
    """A line whose private data is hidden by escapes: redact the decoded strings and write the line again."""
    try:
        new = json.dumps(_redact_value(json.loads(line)), separators=(",", ":")) + ("\r" if line.endswith("\r") else "")
    except (ValueError, RecursionError):
        new = line
    return _redact_plain(unescape(new)) if scan_text(new) else new


def redact_text(text: str) -> str:
    """Replace private paths, account usage, emails and keys in text. Output stays valid for JSON lines.
    Whatever scan_text finds afterwards is removed too, so that pack never hands over what check refuses."""
    text = _redact_plain(text)
    if not scan_text(text):
        return text
    return "\n".join(_redact_hidden(line) if scan_text(line) else line for line in text.split("\n"))


def _redact_plain(text: str) -> str:
    text = drop_account_usage(text)
    text = MOUNT_RE.sub(lambda m: f"/{m.group(1)}/<redacted>", text)
    text = HOME_ANY.sub(lambda m: f"/{m.group(1)}/<redacted>", text)
    text = WIN_HOME.sub(lambda m: m["head"] + "<redacted>", text)
    parts, last = [], 0
    for start, end in emails(text):
        parts += [text[last:start], "<redacted-email>"]
        last = end
    text = "".join(parts) + text[last:]
    text = IP_RE.sub("<redacted-ip>", text)
    for kind, rx in KEY_RES:
        text = rx.sub(f"<redacted-{kind.replace(' ', '-')}>", text)
    return text


def scan_text(text: str) -> list[str]:
    """Kinds of private data found in text (never the values themselves): as written, with escaped slashes and @ read
    as such, and in the decoded JSON strings."""
    decoded = "\0".join(_json_strings(text))                     # the NUL keeps a match from spanning two strings
    found: dict[str, None] = {}
    written = dict.fromkeys((text, unescape(text)))
    for view in written:
        found.update(dict.fromkeys(_scan_plain(view)))
    for view in dict.fromkeys((decoded, unescape(decoded))):
        found.update(dict.fromkeys(_scan_plain(view, decoded=True)))
    return list(found)


def _scan_plain(text: str, *, decoded: bool = False) -> list[str]:
    found: list[str] = []
    if HOME_RE.search(text) or WIN_HOME.search(text):
        found.append("home path")
    if emails(text):
        found.append("email")
    for m in IP_RE.finditer(text):
        if _ip_is_private(m.group(1)):
            found.append("private IP")
            break
    for kind, rx in KEY_RES:
        if decoded and kind == "secret assignment":
            rx = SECRET_NOT_A_CALL
        if rx.search(text):
            found.append(kind)
    return found


def reviewer_hits(text: str) -> int:
    return len(REVIEWER_RE.findall(text))
