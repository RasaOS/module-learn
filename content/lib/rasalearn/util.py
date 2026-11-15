"""Small shared helpers: canonical JSON, hashing, atomic writes, ids, locks."""

import base64
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import secrets
import tempfile

# A brain id: dot-free, dashed lowercase (PLAN §16.3, canon task AE-006).
BRAIN_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# A control id: dotted lowercase segments, e.g. `vault.add`, `contacts.delete_hard`.
CONTROL_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}(?:\.[a-z][a-z0-9_]{0,31}){0,4}$")
# Caller-facing identifiers in the bridge (PLAN §23.2, B-02).
IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
PY_KEYWORDS = {
    "false", "none", "true", "and", "as", "assert", "async", "await", "break", "class",
    "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
    "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise",
    "return", "try", "while", "with", "yield",
}
# Text that may appear in generated context files (PLAN §12.1).
SAFE_TEXT_RE = re.compile(r"[^A-Za-z0-9 ._:\-]")


class LearnError(Exception):
    """An error reported back to the caller as a typed, readable failure."""

    def __init__(self, code, message, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra

    def to_dict(self):
        out = {"code": self.code, "message": self.message}
        out.update(self.extra)
        return out


def canon(obj):
    """Canonical JSON bytes: sorted keys, no whitespace, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def new_token(nbytes=24):
    return secrets.token_urlsafe(nbytes)


def short_nonce():
    """A short confirmation nonce a human types back (4 lowercase letters + 2 digits)."""
    letters = "abcdefghjkmnpqrstuvwxyz"
    return "".join(secrets.choice(letters) for _ in range(4)) + "".join(
        secrets.choice("23456789") for _ in range(2)
    )


def b64e(data):
    return base64.b64encode(data).decode("ascii")


def b64d(text):
    return base64.b64decode(text.encode("ascii"))


def fsync_dir(path):
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write(path, data, mode=0o644):
    """Write bytes to `path` atomically (temp file in the same dir + rename)."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    fsync_dir(d)


def dumps_pretty(obj):
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path, obj, mode=0o644):
    atomic_write(path, dumps_pretty(obj), mode=mode)


def read_jsonl(path):
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    except FileNotFoundError:
        pass
    return out


def file_digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_rel(rel):
    """Validate a relative path: no absolute paths, no `..`, no empty parts."""
    if not rel or rel.startswith("/") or "\x00" in rel:
        raise LearnError("bad_path", "path must be relative and non-empty")
    parts = rel.split("/")
    for p in parts:
        if p in ("", ".", ".."):
            raise LearnError("bad_path", "path contains an empty, '.' or '..' segment")
    return rel


def safe_join(root, rel):
    """Join and refuse symlinks anywhere below `root` (PLAN I-21)."""
    rel = safe_rel(rel)
    path = os.path.join(root, *rel.split("/"))
    cur = root
    for part in rel.split("/"):
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            raise LearnError("symlink", "symlinks are not allowed inside a brain: " + rel)
    return path


def safe_text(text, limit=80):
    """Reduce any string to the generated-context charset and cap its length."""
    text = SAFE_TEXT_RE.sub(" ", str(text))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


@contextlib.contextmanager
def file_lock(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def ident_from(text, taken=None):
    """Mint a caller-facing identifier from arbitrary text (PLAN §23.2 identifier rule)."""
    s = re.sub(r"[^a-z0-9_]", "_", str(text).lower())
    s = re.sub(r"_+", "_", s).strip("_")
    if not s or not s[0].isalpha():
        s = "op_" + s
    s = s[:48]
    if not IDENT_RE.match(s) or s in PY_KEYWORDS or s.startswith("__"):
        s = "op_" + sha256_hex(text)[:8]
    if taken is not None and s in taken:
        raise LearnError("ident_collision", "two operations normalize to the same identifier: " + s)
    return s
