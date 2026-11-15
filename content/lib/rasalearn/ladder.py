"""The ladder: stamp-event replay, rungs, and gate statistics (PLAN §5).

A brain's rung is never stored; it is the result of replaying `.state/stamps.jsonl`.
Rungs 0-3 are brain-level, 4-8 per control (and per skill at 8), 9 is brain-level
again. The brain's core rung is the minimum over in-scope (non-irreversible)
controls.
"""

import math

RUNG_NAMES = ["Charter", "Locate", "Identify", "Connect", "Map", "Classify", "Probe",
              "Model", "Skills", "Task", "Maintain"]

CLASSES = ("observe", "reversible-candidate", "reversible", "bounded", "irreversible")
NEVER_REVERSIBLE = ("messaging", "payment", "publishing", "external_callback", "physical_contact", "security")

DEFAULTS = {"N": 5, "M": 20, "K": 5, "wilson_lb": 0.80, "W": 50}
FLOORS = {"N": 3, "M": 10, "K": 3, "wilson_lb": 0.70, "W": 10}


def ladder_params(charter):
    """Charter may raise the defaults, never go below the floors."""
    out = dict(DEFAULTS)
    asked = (charter or {}).get("ladder", {}) or {}
    for k, floor in FLOORS.items():
        if k in asked:
            v = asked[k]
            out[k] = max(v, floor) if isinstance(v, (int, float)) else out[k]
    return out


def wilson(successes, trials, z=1.96):
    """Wilson score interval (lower, upper)."""
    if trials <= 0:
        return 0.0, 1.0
    p = successes / trials
    denom = 1 + z * z / trials
    centre = p + z * z / (2 * trials)
    margin = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials))
    return max(0.0, (centre - margin) / denom), min(1.0, (centre + margin) / denom)


def replay(stamps):
    st = {"brain": set(), "controls": {}, "skills": {}, "suspended": None, "retired": False,
          "charter": None, "exposed": None, "events": len(stamps)}
    for e in stamps:
        ev = e.get("event")
        if ev == "charter":
            st["charter"] = {"version": e.get("version"), "digest": e.get("digest")}
        elif ev == "pass":
            r = e["rung"]
            if e.get("skill"):
                st["skills"][e["skill"]] = {"digest": e.get("digest")}
            elif e.get("control"):
                st["controls"].setdefault(e["control"], set()).add(r)
            else:
                st["brain"].add(r)
                if r == 9:
                    st["exposed"] = e.get("exposed", {})
        elif ev == "reopen":
            r = e["rung"]
            c = e.get("control")
            if e.get("skill"):
                st["skills"].pop(e["skill"], None)
            elif c:
                st["controls"][c] = {x for x in st["controls"].get(c, set()) if x < r}
                st["brain"].discard(9)
                st["exposed"] = None
            else:
                st["brain"] = {x for x in st["brain"] if x < r}
                if r <= 8:
                    for cid in list(st["controls"]):
                        st["controls"][cid] = {x for x in st["controls"][cid] if x < max(r, 4)}
                    if r <= 4:
                        st["controls"] = {}
                    st["skills"] = {}
                st["exposed"] = None
        elif ev == "suspend":
            st["suspended"] = e.get("cause", "suspended")
        elif ev == "resume":
            st["suspended"] = None
        elif ev == "retire":
            st["retired"] = True
    return st


def _contiguous(passed, lo, hi, base):
    r = base
    for x in range(lo, hi + 1):
        if x in passed:
            r = x
        else:
            break
    return r


def compute(st, actions):
    """Rungs for the brain and every control, plus the brain state."""
    brain_low = _contiguous(st["brain"], 0, 3, -1)
    controls = actions.get("controls", {})
    per = {}
    for cid, ctl in controls.items():
        if brain_low < 3:
            per[cid] = brain_low
            continue
        r = _contiguous(st["controls"].get(cid, set()), 4, 8, 3)
        if ctl.get("class") == "irreversible" and ctl.get("class_status") == "approved":
            r = min(r, 5)
        per[cid] = r
    in_scope = [c for c, ctl in controls.items()
                if not (ctl.get("class") == "irreversible" and ctl.get("class_status") == "approved")]
    if brain_low < 3 or not in_scope:
        core = brain_low
    else:
        core = min(per[c] for c in in_scope)
    rung = core
    graduated = False
    if 9 in st["brain"] and core >= 8:
        rung = 9
        graduated = True
    if st["retired"]:
        state = "retired"
    elif st["suspended"]:
        state = "suspended"
    elif graduated:
        state = "graduated"
    elif 9 in st["brain"]:
        state = "degraded"
    else:
        state = "learning"
    return {"rung": rung, "core": core, "brain_low": brain_low, "controls": per,
            "in_scope": in_scope, "state": state, "graduated": graduated,
            "skills": sorted(st["skills"]), "charter": st["charter"], "exposed": st["exposed"]}


def risk_at(working_rung):
    """What a control may do while working on `working_rung` (PLAN §5.2)."""
    if working_rung <= 5:
        return "passive"
    if working_rung == 6:
        return "candidate-sandbox"
    if working_rung == 7:
        return "reversible-sandbox"
    return "bounded"


def ladder_md(name, comp, actions, charter):
    lines = ["# Ladder — %s" % name, "", "_Generated by the learn broker from the stamp replay. Do not edit._", ""]
    lines.append("- **State:** %s" % comp["state"])
    lines.append("- **Rung:** %s (%s)" % (comp["rung"], RUNG_NAMES[comp["rung"]] if comp["rung"] >= 0 else "none"))
    if charter:
        lines.append("- **Charter:** version %s" % charter.get("version"))
    lines.append("")
    if comp["controls"]:
        lines += ["| Control | Class | Rung |", "|---|---|---|"]
        for cid in sorted(comp["controls"]):
            ctl = actions["controls"][cid]
            lines.append("| `%s` | %s | %s |" % (cid, ctl.get("class", "unclassified"), comp["controls"][cid]))
        lines.append("")
    if comp["skills"]:
        lines.append("**Skills passed:** " + ", ".join("`%s`" % s for s in comp["skills"]))
        lines.append("")
    return "\n".join(lines) + "\n"
