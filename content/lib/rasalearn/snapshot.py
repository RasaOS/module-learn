"""Snapshots and the snapshot schema (PLAN §5.3).

A snapshot is a flat dict `field -> scalar`. Channels produce them from
channel-level state (a file tree for shell, state-probe responses for http),
never by running target commands with unknown side effects.

The schema gives each field a comparator. `ignore` and `numeric±tol` entries
must be justified by idle snapshot pairs (no act in between) that show the
variation; they are frozen when the human signs rung 5.
"""

import fnmatch
import math

from .util import LearnError, canon, sha256_hex

COMPARATORS = ("exact", "ignore", "numeric")
MAX_FIELDS = 20000


def flatten(prefix, value, out, depth=0):
    """Flatten JSON into `prefix#a.b[id].c` scalar fields. Lists of objects with
    an `id` are keyed by id so ordering changes don't look like edits."""
    if len(out) > MAX_FIELDS:
        return
    if depth > 12:
        out[prefix] = sha256_hex(canon(value))[:16]
        return
    if isinstance(value, dict):
        if not value:
            out[prefix] = "{}"
        for k in sorted(value):
            key = str(k)
            out_key = prefix + ("." if "#" in prefix and not prefix.endswith("#") else "") + key
            flatten(out_key, value[k], out, depth + 1)
    elif isinstance(value, list):
        if not value:
            out[prefix] = "[]"
        keyed = all(isinstance(x, dict) and "id" in x for x in value)
        for i, item in enumerate(value):
            k = "[%s]" % (item["id"] if keyed else i)
            flatten(prefix + k, item, out, depth + 1)
        out[prefix + "#len"] = len(value)
    else:
        out[prefix] = value


def digest(snap):
    return sha256_hex(canon(snap))


def _entry_for(field, schema):
    for entry in schema.get("fields", []):
        if fnmatch.fnmatchcase(field, entry["match"]):
            return entry
    return None


def compare(before, after, schema):
    """Return the list of differences that matter under the schema."""
    diffs = []
    for field in sorted(set(before) | set(after)):
        entry = _entry_for(field, schema)
        cmp = entry["cmp"] if entry else schema.get("default", "exact")
        a = before.get(field, None)
        b = after.get(field, None)
        if cmp == "ignore":
            continue
        if cmp == "numeric" and isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if abs(b - a) <= float(entry.get("tol", 0)):
                continue
        if a != b or (field in before) != (field in after):
            diffs.append({"field": field, "before": a, "after": b})
    return diffs


def ignored(field, schema):
    entry = _entry_for(field, schema)
    return bool(entry and entry["cmp"] == "ignore")


def validate_entry(entry, idle_pairs):
    """Check a proposed schema entry against idle pairs [(snapA, snapB), ...].

    `ignore` needs >=2 idle pairs in which some matching field varied.
    `numeric` needs >=2 idle pairs; tol must not exceed 3x the observed idle spread.
    """
    if entry.get("cmp") not in ("ignore", "numeric"):
        raise LearnError("bad_schema", "only ignore and numeric entries need declaring; exact is the default")
    if not entry.get("match") or len(entry["match"]) > 200:
        raise LearnError("bad_schema", "match pattern missing or too long")
    if len(idle_pairs) < 2:
        raise LearnError("bad_schema", "needs at least 2 idle snapshot pairs as evidence")
    varied = 0
    spread = 0.0
    for a, b in idle_pairs:
        hit = False
        for field in set(a) | set(b):
            if not fnmatch.fnmatchcase(field, entry["match"]):
                continue
            if a.get(field) != b.get(field):
                hit = True
                if isinstance(a.get(field), (int, float)) and isinstance(b.get(field), (int, float)):
                    spread = max(spread, abs(b[field] - a[field]))
        varied += 1 if hit else 0
    if entry["cmp"] == "ignore" and varied < 2:
        raise LearnError("unjustified", "no variation in the matching fields across %d idle pairs; "
                         "a field that does not vary on its own cannot be ignored" % len(idle_pairs))
    if entry["cmp"] == "numeric":
        tol = float(entry.get("tol", 0))
        if varied < 2:
            raise LearnError("unjustified", "numeric tolerance needs observed idle variation in >=2 pairs")
        if math.isnan(tol) or tol < 0 or tol > 3 * spread:
            raise LearnError("unjustified", "tol %.6g exceeds 3x the observed idle spread %.6g" % (tol, spread))
    return {"match": entry["match"], "cmp": entry["cmp"], "tol": entry.get("tol")}
