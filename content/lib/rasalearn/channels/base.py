"""Channel base: parameter validation and the redaction every channel applies."""

import re

from ..util import LearnError

MAX_TEXT = 64 * 1024
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_PHONE = re.compile(r"\+?\d[\d ().-]{7,}\d")


class ChannelContext:
    """What the broker hands a channel: identity, sandbox location, secrets, nonce source."""

    def __init__(self, brain_id, state_dir, secret_lookup, keys_dir, isolation):
        self.brain_id = brain_id
        self.state_dir = state_dir
        self.secret_lookup = secret_lookup   # (name, host) -> value or None
        self.keys_dir = keys_dir
        self.isolation = isolation           # "bwrap" | "sandbox-exec" | "none"
        self.secret_values = []              # filled by the broker for scrubbing


def validate_param(name, spec, value):
    """Closed parameter types (PLAN §23.2b): string (pattern), integer (min/max), boolean, enum."""
    t = spec.get("type", "string")
    if t == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise LearnError("bad_arg", "%s must be an integer" % name)
        if "min" in spec and value < spec["min"]:
            raise LearnError("bad_arg", "%s below minimum %s" % (name, spec["min"]))
        if "max" in spec and value > spec["max"]:
            raise LearnError("bad_arg", "%s above maximum %s" % (name, spec["max"]))
        return str(value)
    if t == "boolean":
        if not isinstance(value, bool):
            raise LearnError("bad_arg", "%s must be true or false" % name)
        return "true" if value else "false"
    if t == "enum":
        if value not in spec.get("values", []):
            raise LearnError("bad_arg", "%s must be one of the learned values" % name)
        return str(value)
    if not isinstance(value, str):
        raise LearnError("bad_arg", "%s must be a string" % name)
    if any(c in value for c in "\x00\r\n"):
        raise LearnError("bad_arg", "%s contains a control character" % name)
    pattern = spec.get("pattern", r"^[A-Za-z0-9 _.,@:+\-]{0,200}$")
    if len(pattern) > 200:
        raise LearnError("bad_spec", "parameter pattern too long")
    if not re.fullmatch(pattern.lstrip("^").rstrip("$"), value):
        raise LearnError("bad_arg", "%s does not match its learned pattern" % name)
    return value


def check_args(control, args):
    params = control.get("params", {})
    args = args or {}
    unknown = set(args) - set(params)
    if unknown:
        raise LearnError("bad_arg", "unknown argument(s): " + ", ".join(sorted(unknown)))
    out = {}
    for name, spec in params.items():
        if name not in args:
            if spec.get("required", True):
                raise LearnError("bad_arg", "missing argument: " + name)
            continue
        out[name] = validate_param(name, spec, args[name])
    return out


def scrub(text, secret_values):
    """Replace known secret values with their reference (PLAN §4.1)."""
    if not isinstance(text, str):
        return text
    for name, value in secret_values:
        if value and len(value) >= 4:
            text = text.replace(value, "{{secret:%s}}" % name)
    return text


def scrub_obj(obj, secret_values):
    if isinstance(obj, str):
        return scrub(obj, secret_values)
    if isinstance(obj, list):
        return [scrub_obj(x, secret_values) for x in obj]
    if isinstance(obj, dict):
        return {scrub(str(k), secret_values): scrub_obj(v, secret_values) for k, v in obj.items()}
    return obj


def pii_spans(text):
    """Personal-data detectors used for agent_output tokenization (PLAN §23.4, B-13)."""
    hits = []
    for rx, kind in ((_EMAIL, "email"), (_CARD, "card"), (_PHONE, "phone")):
        for m in rx.finditer(text):
            hits.append((m.start(), m.end(), kind))
    hits.sort()
    merged = []
    for h in hits:
        if merged and h[0] < merged[-1][1]:
            continue
        merged.append(h)
    return merged
