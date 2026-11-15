"""check-brain — offline verifier for learned brains (PLAN §14.2).

Reads only the brain and the project's `.claude/learn/broker.pub`. Never writes.
Exit 0 = clean (warnings allowed), 1 = errors, 2 = cannot run.
"""

import argparse
import json
import os
import re
import sys

from .ladder import CLASSES, compute, ladder_params, replay, wilson
from .snapshot import compare
from .store import BRAIN_PREFIX, Brain, parse_charter
from .util import IDENT_RE, LearnError, canon, sha256_hex

NAME_RE_NOW = re.compile(r"^rasa\.domain\.learned\.[a-z0-9]+(-[a-z0-9]+)*$")
NAME_RE_G2 = re.compile(r"^[a-z][a-z0-9-]*\.domain\.learned\.[a-z0-9]+(-[a-z0-9]+)*$")
FORBIDDEN_VOCAB = ("MANIFEST.json", "bootstrap/", "foundation.json", "manifest contract")
SECRET_PATTERNS = (re.compile(r"AKIA[0-9A-Z]{16}"), re.compile(r"ghp_[A-Za-z0-9]{30,}"),
                   re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), re.compile(r"sk-[A-Za-z0-9]{32,}"),
                   re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"))
NOT_YET = ("I-08 (AST action-id scan beyond submit-time lint)", "I-11 (standing approvals)",
           "I-14 (re-validating schema evidence)", "I-17 (deps.lock)", "I-18 (cross-brain unit fingerprints)",
           "I-20 (instruction-text scan of generated context)", "I-22 (recheck skill imports)",
           "I-23 (artifact manifest)", "I-24 (SKILL.md presence)")


class Report:
    def __init__(self, brain_id):
        self.brain = brain_id
        self.errors = []
        self.warnings = []

    def err(self, inv, msg):
        self.errors.append((inv, msg))

    def warn(self, inv, msg):
        self.warnings.append((inv, msg))


def check(brain_path, pub_text):
    b = Brain(brain_path)
    r = Report(b.id)
    # I-25 open transaction
    if os.path.exists(b.journal_path()):
        r.err("I-25", "incomplete transaction in .state/txn (a crash, not tampering): start the broker to recover it")
        return r
    # I-21 symlinks + ids (owned_files raises on symlinks)
    try:
        b.owned_files()
    except LearnError as e:
        r.err("I-21", e.message)
        return r
    # I-01 manifest
    m = b.manifest()
    for f in ("rasa.json", "VERSION", "README.md", "CLAUDE.md", "CHANGELOG.md", ".gitignore"):
        if not b.exists(f):
            r.err("I-01", "required file missing: " + f)
    if not os.path.isdir(b.p("content")):
        r.err("I-01", "content/ is required for domain Elements")
    if m.get("kind") != "domain":
        r.err("I-01", "kind must be domain")
    if not m.get("$schema"):
        r.err("I-01", "$schema is required (EC §5)")
    name = m.get("name", "")
    if not NAME_RE_NOW.match(name):
        if NAME_RE_G2.match(name):
            r.warn("I-01", "name uses the publisher form, valid only once canon task SA-0XX (G2) locks")
        else:
            r.err("I-01", "name does not match <publisher>.domain.learned.<id>")
    rasa = m.get("rasa") or {}
    if rasa.get("shape_pattern") != "learned" or not rasa.get("authored_by"):
        r.err("I-01", "rasa.shape_pattern must be learned and rasa.authored_by present")
    for rel in ("README.md", "CLAUDE.md", "LADDER.md", "CHANGELOG.md"):
        text = b.read_text(rel)
        for term in FORBIDDEN_VOCAB:
            if term in text:
                r.err("I-01", "forbidden vocabulary %r in %s" % (term, rel))
    # I-05 seal
    for p in b.verify_seal(pub_text):
        r.err("I-05", p)
    # I-03 stamp chain
    prev = ""
    stamps = b.stamps()
    for st in stamps:
        body = {k: v for k, v in st.items() if k != "hash"}
        if st.get("prev") != prev or sha256_hex(canon(body)) != st.get("hash"):
            r.err("I-03", "stamp chain broken at seq %s" % st.get("seq"))
            break
        prev = st["hash"]
    seal = b.read_json(".state/seal.json", {}) or {}
    if stamps and seal.get("stamp_head", {}).get("hash") != stamps[-1]["hash"]:
        r.err("I-03", "stamp head differs from the sealed head")
    # I-04 observation chain
    prev = ""
    chain = b.chain()
    hashes = {}
    for line in chain:
        if line.get("prev") != prev:
            r.err("I-04", "observation chain broken at %s" % line.get("id"))
            break
        rec = b.record_by_hash(line["hash"])
        if rec is None:
            r.warn("I-04", "record body pruned or missing for %s (hash still chained)" % line["id"])
        elif sha256_hex(canon(rec)) != line["hash"]:
            r.err("I-04", "record %s does not match its chained hash" % line["id"])
        hashes[line["id"]] = line["hash"]
        prev = line["hash"]
    if chain and seal.get("log_head", {}).get("hash") != chain[-1]["hash"]:
        r.err("I-04", "observation chain head differs from the sealed head (records deleted or added?)")
    # I-15 charter
    st = replay(stamps)
    charter_text = b.read_text("CHARTER.md") if b.exists("CHARTER.md") else None
    if st["charter"]:
        if charter_text is None or sha256_hex(charter_text) != st["charter"]["digest"]:
            r.err("I-15", "CHARTER.md does not match the last signed charter digest")
    elif charter_text is not None:
        r.err("I-15", "CHARTER.md present but no signed charter event")
    # I-16 version
    version = b.read_text("VERSION").strip()
    if version != m.get("version"):
        r.err("I-16", "VERSION (%s) != rasa.json version (%s)" % (version, m.get("version")))
    head = re.search(r"^## ([0-9]+\.[0-9]+\.[0-9]+)", b.read_text("CHANGELOG.md"), re.M)
    if not head or head.group(1) != version:
        r.err("I-16", "CHANGELOG head does not match VERSION")
    # I-06/I-07 facts
    for f in b.facts():
        if not f.get("relation") or not f.get("subject") or not f.get("cites"):
            r.err("I-06", "unstructured fact %s" % f.get("id"))
            continue
        for c in f["cites"]:
            if c.get("brain") == "self" and hashes.get(c.get("obs")) != c.get("hash"):
                r.err("I-07", "fact %s cites %s with a wrong or unknown hash" % (f.get("id"), c.get("obs")))
    # I-09 classes
    acts = b.actions()
    for cid, ctl in acts.get("controls", {}).items():
        if ctl.get("class") not in (None,) + CLASSES:
            r.err("I-09", "unknown class on %s" % cid)
        if ctl.get("class") == "reversible-candidate" and not ctl.get("undo"):
            r.err("I-09", "%s is a reversible candidate without an undo" % cid)
    comp = compute(st, acts)
    # I-02 ladder doc
    if "**Rung:** %s" % comp["rung"] not in b.read_text("LADDER.md"):
        r.err("I-02", "LADDER.md does not match the stamp replay")
    # I-10 intents vs results
    recs = b.records()
    results_for = {x.get("intent") for x in recs if x["kind"] == "act-result"}
    for x in recs:
        if x["kind"] == "act-intent" and x["id"] not in results_for:
            r.warn("I-10", "act %s has no result: outcome unknown (crash during an act?)" % x["id"])
    # I-12 recompute rung-7 metrics for controls that passed 7
    charter = parse_charter(charter_text) if charter_text else None
    P = ladder_params(charter)
    passed7 = [s for s in stamps if s.get("event") == "pass" and s.get("rung") == 7 and s.get("control")]
    for s in passed7:
        c = s["control"]
        cls = acts["controls"].get(c, {}).get("class")
        trials = [x for x in recs if x["kind"] == "act-result" and x.get("control") == c
                  and x.get("prediction_ok") is not None
                  and (x.get("prediction_nonnull") or cls == "observe")]
        succ = sum(1 for x in trials if x["prediction_ok"])
        lb, _ = wilson(succ, len(trials))
        if len(trials) < P["M"] or lb < P["wilson_lb"] - 1e-9:
            r.err("I-12", "rung 7 on %s is not supported by its prediction records (%d/%d, lb %.2f)"
                  % (c, succ, len(trials), lb))
    # I-13 skills
    skills = b.skills()
    for name, meta in skills.items():
        src = b.read_text("content/skills/%s/skill.py" % name)
        if sha256_hex(src) != meta.get("digest"):
            r.err("I-13", "skill %s does not match its recorded digest" % name)
        if name in st["skills"] and st["skills"][name].get("digest") != meta.get("digest"):
            r.err("I-13", "skill %s differs from its rung-8 stamp" % name)
    # I-19 secrets
    for rel in b.owned_files():
        try:
            text = b.read_text(rel)
        except UnicodeDecodeError:
            continue
        for rx in SECRET_PATTERNS:
            if rx.search(text):
                r.err("I-19", "something that looks like a secret in %s" % rel)
                break
    # I-26 bridge manifest identifiers
    man = b.read_json("content/bridge/manifest.json")
    if man:
        seen = set()
        for o in man.get("ops", []):
            if not IDENT_RE.match(o.get("op", "")) or o["op"] in seen:
                r.err("I-26", "bridge op identifier invalid or duplicated: %r" % o.get("op"))
            seen.add(o.get("op"))
            for pid in o.get("params", {}):
                if not IDENT_RE.match(pid):
                    r.err("I-26", "bridge parameter identifier invalid: %r" % pid)
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(prog="check-brain", description="verify learned brains offline")
    ap.add_argument("--project", default=os.getcwd())
    ap.add_argument("brains", nargs="*", help="brain ids (default: all)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    project = os.path.realpath(a.project)
    pub = os.path.join(project, ".claude", "learn", "broker.pub")
    if not os.path.exists(pub):
        print("check-brain: no .claude/learn/broker.pub in %s" % project, file=sys.stderr)
        return 2
    with open(pub) as f:
        pub_text = f.read()
    edir = os.path.join(project, "elements")
    ids = a.brains or [d[len(BRAIN_PREFIX):] for d in sorted(os.listdir(edir))
                       if d.startswith(BRAIN_PREFIX)] if os.path.isdir(edir) else []
    reports = []
    for bid in ids:
        try:
            reports.append(check(os.path.join(edir, BRAIN_PREFIX + bid), pub_text))
        except LearnError as e:
            rep = Report(bid)
            rep.err("I-00", e.message)
            reports.append(rep)
    errors = sum(len(r.errors) for r in reports)
    if a.json:
        print(json.dumps([{"brain": r.brain, "errors": r.errors, "warnings": r.warnings} for r in reports],
                         indent=2))
    else:
        for r in reports:
            status = "OK" if not r.errors else "FAIL"
            print("%-30s %s (%d errors, %d warnings)" % (r.brain, status, len(r.errors), len(r.warnings)))
            for inv, msg in r.errors:
                print("   ERROR %s %s" % (inv, msg))
            for inv, msg in r.warnings:
                print("   warn  %s %s" % (inv, msg))
        print("not yet implemented: " + "; ".join(NOT_YET))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
