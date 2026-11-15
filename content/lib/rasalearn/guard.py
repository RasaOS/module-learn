"""The guard: every act is checked here before a channel runs it (PLAN §4.3, §6).

Fail closed: anything unclassified, unapproved, out of bounds, above the
principal's ceiling, or on a brain whose seal does not verify is refused.
"""

import os
import time

from .ladder import risk_at
from .util import LearnError, canon, sha256_hex

CLASS_RANK = {"observe": 0, "reversible-candidate": 1, "reversible": 2, "bounded": 3, "irreversible": 4}


def args_sha(args):
    return sha256_hex(canon(args or {}))


def check_bounds(control, args, bounds, sandbox_root=None):
    """Typed bound predicates from the closed set (PLAN §6.2)."""
    for pred in bounds or []:
        kind = pred.get("kind")
        p = pred.get("param")
        v = (args or {}).get(p)
        if kind == "range":
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v < pred["lo"] or v > pred["hi"]:
                raise LearnError("out_of_bounds", "%s outside the approved range [%s, %s]" % (p, pred["lo"], pred["hi"]))
        elif kind == "enum":
            if v not in pred.get("values", []):
                raise LearnError("out_of_bounds", "%s is not one of the approved values" % p)
        elif kind in ("path_under", "path_not_under"):
            if not isinstance(v, str):
                raise LearnError("out_of_bounds", "%s must be a path" % p)
            root = pred["root"]
            base = sandbox_root or os.getcwd()
            real = os.path.realpath(os.path.join(base, v))
            rroot = os.path.realpath(os.path.join(base, root))
            inside = real == rroot or real.startswith(rroot + os.sep)
            if kind == "path_under" and not inside:
                raise LearnError("out_of_bounds", "%s must stay under %s" % (p, root))
            if kind == "path_not_under" and inside:
                raise LearnError("out_of_bounds", "%s must not be under %s" % (p, root))
        elif kind == "rate":
            continue  # enforced by the broker's pooled rate store
        else:
            raise LearnError("bad_bounds", "unknown bound kind: %s" % kind)


class RatePool:
    """Rates pooled per (unit fingerprint, control) across ALL principals (B-06)."""

    def __init__(self):
        self.events = {}

    def check_and_add(self, key, n, window_s):
        now = time.time()
        q = [t for t in self.events.get(key, []) if now - t < window_s]
        if len(q) >= n:
            raise LearnError("rate_limited", "pooled rate limit reached (%d per %ss)" % (n, window_s))
        q.append(now)
        self.events[key] = q


def decide(*, control_id, control, control_rung, principal, where, restorable, charter,
           approval=None, confirm_ok=False, halted=False, suspended=None):
    """Return a dict describing the decision, or raise LearnError(guard_deny...)."""
    if halted:
        raise LearnError("halted", "the broker is halted; resume at the console")
    if suspended:
        raise LearnError("suspended", "this brain is suspended: %s" % suspended)
    if control is None:
        raise LearnError("unknown_control", "no such control: %s" % control_id)
    cls = control.get("class") if control.get("class_status") == "approved" else None
    if cls is None:
        cls_eff = "irreversible"  # fail closed: unclassified / unapproved
    else:
        cls_eff = cls
    wr = control_rung + 1
    mode = risk_at(wr)
    kind = principal["kind"]
    ceiling = (charter.get("principals") or {}).get("agent_ceiling", "bounded")

    if kind == "service":
        if control_id not in principal.get("ops", []):
            raise LearnError("not_permitted", "this service credential is not scoped to %s" % control_id)
        if cls_eff in ("irreversible", "reversible-candidate"):
            raise LearnError("not_permitted", "services never run irreversible or unverified operations")
    if kind == "agent" and cls_eff != "irreversible" and CLASS_RANK[cls_eff] > CLASS_RANK.get(ceiling, 3):
        raise LearnError("above_ceiling", "above the charter's agent ceiling (%s)" % ceiling)

    if mode == "passive":
        raise LearnError("too_early", "control %s is at rung %d: only passive probes until rung 5 is passed "
                         "(acts start while working on rung 6)" % (control_id, control_rung))
    if cls_eff == "irreversible":
        if kind == "operator" and confirm_ok:
            return {"class": cls_eff, "mode": "operator-confirmed"}
        if approval is None:
            raise LearnError("approval_required", "irreversible (or unclassified) control: needs a "
                             "per-action approval from the human at the broker console")
        return {"class": cls_eff, "mode": "approved", "approval": approval["id"]}
    if mode in ("candidate-sandbox", "reversible-sandbox"):
        if not restorable:
            raise LearnError("needs_sandbox", "while learning (rungs 6-7) acts run only in a restorable "
                             "context: where=sandbox with a working reset")
        if cls_eff == "reversible-candidate" and mode != "candidate-sandbox":
            pass
        return {"class": cls_eff, "mode": mode}
    # working rung >= 8
    if cls_eff == "reversible-candidate":
        if not restorable:
            raise LearnError("needs_sandbox", "an unverified candidate never runs outside the sandbox")
    return {"class": cls_eff, "mode": mode}
