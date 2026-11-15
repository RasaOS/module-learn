"""learn-broker — the trusted core (PLAN §2, §3).

Run it yourself, in your own terminal, from the project you want to learn in:

    .claude/learn/bin/learn-broker

It is the only writer of brain state; it owns the channels and the keys; its
terminal is the **console** where you approve risky steps. The model talks to
it only through the `learn` client over a local socket, and can only propose.
"""

import argparse
import ast
import getpass
import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback

from . import __version__, SCHEMA
from . import index as indexmod
from . import sandbox as sandboxmod
from .channels import IMPLEMENTED, PLANNED, make_channel
from .channels.base import ChannelContext, pii_spans
from .channels.shell import detect_isolation
from .guard import RatePool, args_sha, check_bounds, decide
from .ladder import (CLASSES, NEVER_REVERSIBLE, RUNG_NAMES, compute, ladder_md, ladder_params,
                     replay, wilson)
from .sign import Keys, format_public, parse_public
from .snapshot import compare, digest as snap_digest, ignored, validate_entry
from .store import BRAIN_PREFIX, Brain, brain_folder, create_brain, parse_charter
from .util import (BRAIN_ID_RE, CONTROL_ID_RE, LearnError, atomic_write, canon, dumps_pretty,
                   file_lock, ident_from, new_token, now_iso, read_json, safe_text, sha256_hex,
                   short_nonce, today, write_json)

FACT_RELATIONS = ("effect-sign", "magnitude", "range", "precondition", "latency", "identity", "undo",
                  "schema-request", "schema-response", "auth", "pagination", "rate-limit",
                  "idempotency", "caching", "error-shape", "async", "link", "version")
SKILL_IMPORTS = {"json", "math", "re", "time", "datetime", "itertools", "functools", "collections",
                 "statistics", "string", "decimal", "fractions"}
SKILL_FORBIDDEN_NAMES = {"__import__", "exec", "eval", "compile", "open", "getattr", "setattr",
                         "delattr", "globals", "locals", "vars", "breakpoint", "input", "memoryview",
                         "__builtins__", "__loader__", "__spec__"}
POST_OPS = ("eq", "ne", "gt", "ge", "lt", "le", "exists", "absent")
MAX_REQ = 2 * 1024 * 1024


def default_state_dir():
    env = os.environ.get("RASA_LEARN_STATE")
    if env:
        return os.path.abspath(env)
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "rasa-learn")


def project_key(project):
    return sha256_hex(os.path.realpath(project))[:12]


def socket_path(project):
    p = os.path.join(os.path.realpath(project), ".claude", "learn", "run", "broker.sock")
    if len(p) < 100:
        return p
    return os.path.join("/tmp", "rasa-learn-%d" % os.getuid(), project_key(project) + ".sock")


class Broker:
    def __init__(self, project, state_dir=None, *, dev_unsandboxed_skills=False, piped_console=False,
                 rekey=False, out=None):
        self.project = os.path.realpath(project)
        self.learn_dir = os.path.join(self.project, ".claude", "learn")
        if not os.path.isdir(self.learn_dir):
            raise LearnError("not_installed", "no .claude/learn in %s: run module-learn's bin/init on it first"
                             % self.project)
        self.elements_dir = os.path.join(self.project, "elements")
        os.makedirs(self.elements_dir, exist_ok=True)
        os.makedirs(os.path.join(self.learn_dir, "drafts"), exist_ok=True)
        os.makedirs(os.path.join(self.learn_dir, "run"), exist_ok=True)
        self.state_dir = os.path.abspath(state_dir or default_state_dir())
        os.makedirs(self.state_dir, mode=0o700, exist_ok=True)
        os.chmod(self.state_dir, 0o700)
        self.keys = Keys(self.state_dir)
        self.pstate = os.path.join(self.state_dir, "projects", project_key(self.project))
        os.makedirs(self.pstate, mode=0o700, exist_ok=True)
        self.out = out or sys.stdout
        self.pub_text = format_public(self.keys.public)
        self._install_pubkey(rekey)
        self.config = self._load_config()
        self.lock = threading.RLock()
        self.queue = read_json(os.path.join(self.pstate, "queue.json"), {"items": [], "next": 1})
        self.tokens = read_json(os.path.join(self.pstate, "tokens.json"), {})
        self.secrets = read_json(os.path.join(self.pstate, "secrets.json"), {})
        self.pii = read_json(os.path.join(self.pstate, "pii.json"), {})
        self.pairing = {}
        self.pending_confirm = {}
        self.halted = False
        self.isolation = detect_isolation()
        self.skill_sandbox = sandboxmod.detect()
        self.dev_unsandboxed_skills = bool(dev_unsandboxed_skills)
        self.console_mode = "piped-dev" if piped_console else "tty"
        self.rates = RatePool()
        self._channels = {}
        self.operator_token = self._rotate_operator()
        for d in self._brain_dirs():
            try:
                if Brain(d, self.keys).recover():
                    self.say("recovered an interrupted transaction in %s" % os.path.basename(d))
            except LearnError as e:
                self.say("warning: %s" % e.message)

    # ---- setup -------------------------------------------------------------
    def say(self, text):
        try:
            self.out.write(text.rstrip("\n") + "\n")
            self.out.flush()
        except (OSError, ValueError):
            pass

    def _install_pubkey(self, rekey):
        path = os.path.join(self.learn_dir, "broker.pub")
        if os.path.exists(path):
            with open(path) as f:
                existing = f.read()
            if existing.strip() != self.pub_text.strip():
                if not rekey:
                    raise LearnError("pubkey_mismatch", "this project's brains were sealed by a different broker "
                                     "key (.claude/learn/broker.pub). Start with --rekey to re-seal them under "
                                     "this broker's key (only brains whose seals verify under the old key are re-sealed).")
                for d in self._brain_dirs():
                    b = Brain(d, self.keys)
                    problems = b.verify_seal(existing)
                    if problems:
                        raise LearnError("rekey_refused", "%s does not verify under the old key: %s"
                                         % (os.path.basename(d), problems[0]))
                atomic_write(path, self.pub_text)
                for d in self._brain_dirs():
                    Brain(d, self.keys).seal()
                return
        atomic_write(path, self.pub_text)

    def _load_config(self):
        cfg = {"publisher": "rasa"}
        cfg.update(read_json(os.path.join(self.learn_dir, "config.json"), {}) or {})
        if not re.fullmatch(r"[a-z][a-z0-9-]*", str(cfg.get("publisher", ""))):
            raise LearnError("bad_config", "config.json publisher must be lowercase letters, digits and dashes")
        return cfg

    def _save(self, name, obj):
        write_json(os.path.join(self.pstate, name), obj, mode=0o600)

    def _rotate_operator(self):
        tok = new_token()
        self._add_token(tok, {"kind": "operator", "id": "operator", "expires": time.time() + 12 * 3600})
        atomic_write(os.path.join(self.pstate, "operator.token"), tok + "\n", mode=0o600)
        return tok

    def _add_token(self, tok, info):
        info = dict(info)
        info["created"] = now_iso()
        self.tokens[sha256_hex(tok)] = info
        self._save("tokens.json", self.tokens)

    def principal(self, tok):
        if not tok:
            raise LearnError("unauthenticated", "no credential: pair the client first (learn pair <code>)")
        info = self.tokens.get(sha256_hex(tok))
        if not info:
            raise LearnError("unauthenticated", "unknown credential")
        if info.get("expires") and time.time() > info["expires"]:
            raise LearnError("expired", "credential expired; pair again at the console")
        return info

    def _brain_dirs(self):
        if not os.path.isdir(self.elements_dir):
            return []
        return [os.path.join(self.elements_dir, d) for d in sorted(os.listdir(self.elements_dir))
                if d.startswith(BRAIN_PREFIX) and os.path.isdir(os.path.join(self.elements_dir, d))]

    def brain(self, bid):
        if not isinstance(bid, str) or not BRAIN_ID_RE.match(bid):
            raise LearnError("bad_id", "invalid brain id")
        path = os.path.join(self.elements_dir, brain_folder(bid))
        if not os.path.isdir(path):
            raise LearnError("no_brain", "no brain named %s (learn new %s ...)" % (bid, bid))
        b = Brain(path, self.keys)
        b.recover()
        return b

    def _verify(self, b):
        problems = b.verify_seal(self.pub_text)
        if problems:
            raise LearnError("tampered", "brain state changed outside the broker; the guard fails closed. "
                             "Resolve at the console with 'reconcile %s' after checking: %s"
                             % (b.id, "; ".join(problems[:3])))

    # ---- channels ----------------------------------------------------------
    def secret_lookup(self, name, host):
        s = self.secrets.get(name)
        if not s or s.get("host") != host:
            return None
        return s.get("value")

    def channel(self, b, name):
        charter = b.charter()
        if not charter:
            raise LearnError("no_charter", "the charter is not signed yet")
        cfg = (charter.get("channels") or {}).get(name)
        if cfg is None:
            raise LearnError("not_chartered", "channel %s is not in the signed charter" % name)
        key = (b.id, name, sha256_hex(canon(cfg)))
        ch = self._channels.get(key)
        if ch is None:
            ctx = ChannelContext(b.id, self.pstate, self.secret_lookup,
                                 os.path.join(self.state_dir, "keys"), self.isolation)
            ctx.secret_values = [(k, v["value"]) for k, v in self.secrets.items() if v.get("value")]
            cfg = dict(cfg)
            cfg["_env"] = charter.get("env", "sandbox")
            ch = make_channel(name, cfg, ctx)
            self._channels[key] = ch
        return ch

    # ---- generic helpers -----------------------------------------------------
    def comp(self, b, extra_stamps=()):
        return compute(replay(b.stamps() + list(extra_stamps)), b.actions())

    def _finish(self, b, txn, bump=None, note=None, actions=None):
        """Regenerate derived docs inside the txn, bump version if asked, commit."""
        acts = actions if actions is not None else b.actions()
        st = replay(b.stamps() + txn.new_stamps)
        comp = compute(st, acts)
        manifest = b.manifest()
        if "rasa.json" in txn.writes:
            manifest = json.loads(txn.writes["rasa.json"].decode("utf-8"))
        if bump:
            major, minor, patch = (int(x) for x in manifest["version"].split("."))
            if bump == "major":
                major, minor, patch = major + 1, 0, 0
            elif bump == "minor":
                minor, patch = minor + 1, 0
            else:
                patch += 1
            manifest["version"] = "%d.%d.%d" % (major, minor, patch)
            txn.write("VERSION", manifest["version"] + "\n")
            changelog = b.read_text("CHANGELOG.md")
            head, _, rest = changelog.partition("\n## ")
            entry = "## %s — %s\n\n- %s\n" % (manifest["version"], today(), safe_text(note or bump, 200))
            txn.write("CHANGELOG.md", head.rstrip("\n") + "\n\n" + entry + ("\n## " + rest if rest else ""))
            txn.write_json("rasa.json", manifest)
        txn.write("LADDER.md", ladder_md(manifest["name"], comp, acts, st["charter"]))
        txn.write("README.md", self._readme(manifest, comp, acts))
        txn.commit()
        return comp

    def _readme(self, manifest, comp, acts):
        lines = ["# %s" % manifest["name"], "",
                 "Learned brain authored by `rasa.module.learn`. _Generated; do not edit._", "",
                 "- **State:** %s · **Rung:** %s · **Version:** %s" % (comp["state"], comp["rung"], manifest["version"]),
                 "- **Channels:** %s" % ", ".join(manifest["rasa"]["learned"]["channels"]), "",
                 "Controls: %d. Skills passed: %d." % (len(acts.get("controls", {})), len(comp["skills"])), ""]
        return "\n".join(lines) + "\n"

    def _wr(self, comp, control=None):
        if control:
            return comp["controls"].get(control, comp["brain_low"]) + 1
        return comp["rung"] + 1

    def _agent_view(self, principal, charter, obj):
        """agent_output tokenization (B-13): agents see stable placeholders for personal data."""
        mode = ((charter or {}).get("principals") or {}).get("agent_output", "tokenized")
        if principal["kind"] != "agent" or mode == "raw":
            return obj
        changed = [False]

        def tok(s):
            spans = pii_spans(s)
            if not spans:
                return s
            out, last = [], 0
            for a, z, kind in spans:
                val = s[a:z]
                h = "pii_" + sha256_hex(val)[:10]
                if mode == "tokenized":
                    if h not in self.pii:
                        self.pii[h] = val
                        changed[0] = True
                    out.append(s[last:a] + h)
                else:
                    out.append(s[last:a] + "[redacted %s]" % kind)
                last = z
            out.append(s[last:])
            return "".join(out)

        def walk(o):
            if isinstance(o, str):
                return tok(o)
            if isinstance(o, list):
                return [walk(x) for x in o]
            if isinstance(o, dict):
                return {k: walk(v) for k, v in o.items()}
            return o

        res = walk(obj)
        if changed[0]:
            self._save("pii.json", self.pii)
        return res

    def _detokenize(self, args):
        def walk(o):
            if isinstance(o, str):
                return re.sub(r"pii_[0-9a-f]{10}", lambda m: self.pii.get(m.group(0), m.group(0)), o)
            if isinstance(o, list):
                return [walk(x) for x in o]
            if isinstance(o, dict):
                return {k: walk(v) for k, v in o.items()}
            return o
        return walk(args)

    # ---- human queue ---------------------------------------------------------
    def enqueue(self, kind, brain_id, render, payload, model_text=None):
        with self.lock:
            iid = "h-%04d" % self.queue["next"]
            self.queue["next"] += 1
            item = {"id": iid, "kind": kind, "brain": brain_id, "render": render, "payload": payload,
                    "model_text": model_text, "nonce": short_nonce(), "status": "pending", "created": now_iso()}
            self.queue["items"].append(item)
            self._save("queue.json", self.queue)
        self.say("\n[console] %s waiting: %s (%s) — type 'show %s'" % (iid, kind, brain_id, iid))
        return iid

    def item(self, iid):
        for it in self.queue["items"]:
            if it["id"] == iid:
                return it
        raise LearnError("no_item", "no queue item " + str(iid))

    def resolve(self, iid, decision, nonce=None, answer=None, by="console"):
        """Called only from the console (never over the socket)."""
        with self.lock:
            it = self.item(iid)
            if it["status"] != "pending":
                raise LearnError("not_pending", "%s is already %s" % (iid, it["status"]))
            if decision == "deny":
                it["status"] = "denied"
                self._save("queue.json", self.queue)
                return "denied"
            if nonce != it["nonce"]:
                raise LearnError("bad_nonce", "type the nonce shown with the item: approve %s <nonce>" % iid)
            handler = getattr(self, "_apply_" + it["kind"])
            result = handler(it, answer=answer, by=by)
            it["status"] = "approved" if it["kind"] != "question" else "answered"
            it["result"] = result
            self._save("queue.json", self.queue)
            return result

    def _human_record(self, txn, it, by, extra=None):
        body = {"item": it["id"], "item_kind": it["kind"], "by": "human:%s" % by,
                "console": self.console_mode, "render_sha": sha256_hex(it["render"])}
        body.update(extra or {})
        return txn.add_record("human", body)

    # ---- ops: identity and pairing -----------------------------------------
    def op_hello(self, principal, args):
        return {"broker": "rasa.module.learn@" + __version__, "project": self.project, "schema": SCHEMA,
                "isolation": self.isolation, "skill_sandbox": self.skill_sandbox or (
                    "dev-unsandboxed" if self.dev_unsandboxed_skills else "unavailable"),
                "console": self.console_mode,
                "you": principal["kind"] if principal else None}

    def op_pair(self, principal, args):
        code = str(args.get("code", "")).strip().lower()
        exp = self.pairing.pop(code, None)
        if not exp or time.time() > exp:
            raise LearnError("bad_code", "unknown or expired pairing code; type 'pair' at the console")
        tok = new_token()
        aid = "agent-" + sha256_hex(tok)[:6]
        self._add_token(tok, {"kind": "agent", "id": aid, "client": safe_text(args.get("client", "claude-code"), 32),
                              "expires": time.time() + 12 * 3600})
        self.say("[console] paired %s" % aid)
        return {"token": tok, "id": aid, "expires_in_s": 12 * 3600}

    # ---- ops: brains ---------------------------------------------------------
    def brain_info(self, b):
        m = b.manifest()
        comp = self.comp(b)
        return {"id": b.id, "name": m.get("name"), "type": m["rasa"]["learned"]["brain_type"],
                "channels": m["rasa"]["learned"]["channels"], "rung": comp["rung"],
                "state": comp["state"], "version": m.get("version")}

    def op_brains(self, principal, args):
        return [self.brain_info(Brain(d, self.keys)) for d in self._brain_dirs()]

    def op_new(self, principal, args):
        bid = args.get("brain")
        channels = args.get("channels") or []
        for c in channels:
            if c in PLANNED:
                raise LearnError("not_implemented", "the %s channel is planned for %s" % (c, PLANNED[c]))
            if c not in IMPLEMENTED:
                raise LearnError("unknown_channel", "unknown channel: %s" % c)
        if not channels:
            raise LearnError("bad_args", "name at least one channel (shell, http)")
        with self.lock:
            b = create_brain(self.elements_dir, bid, self.config["publisher"], args.get("type", "instance"),
                             channels, self.keys, __version__)
        self._reindex()
        return {"brain": b.id, "path": b.path, "next": "write a charter draft in .claude/learn/drafts/ "
                "(learn charter template %s > .claude/learn/drafts/%s.charter.md), then learn charter submit"
                % (b.id, b.id)}

    def op_charter_template(self, principal, args):
        b = self.brain(args.get("brain"))
        channels = b.manifest()["rasa"]["learned"]["channels"]
        tpl_path = os.path.join(self.learn_dir, "templates", "charter.md")
        with open(tpl_path, "r", encoding="utf-8") as f:
            tpl = f.read()
        ch = {}
        if "shell" in channels:
            ch["shell"] = {"target": "/ABSOLUTE/PATH/TO/TOOL", "env": {}, "seed_dir": None,
                           "production_dir": None, "passive": [["--help"], ["--version"], ["help", "*"]],
                           "timeout_s": 10}
        if "http" in channels:
            ch["http"] = {"base_url": "http://127.0.0.1:8765", "allow_private": True,
                          "passive_paths": ["/openapi.json", "/"], "state_probes": [],
                          "auth": None, "reset": None, "whoami": None, "timeout_s": 10}
        machine = {"brain": b.id, "target": "", "goal": "", "finish_line": "", "authorization": "",
                   "channels": ch, "env": "sandbox", "risk_ceiling": "bounded",
                   "budgets": {"acts": 2000, "approvals": 20},
                   "principals": {"agent_ceiling": "bounded", "agent_output": "tokenized",
                                  "agent_clients": ["claude-code"]},
                   "ladder": {"N": 5, "M": 10, "K": 3, "wilson_lb": 0.8},
                   "out_of_scope": []}
        return tpl.replace("{{BRAIN}}", b.id).replace("{{CHARTER_JSON}}", json.dumps(machine, indent=2))

    def _draft(self, rel):
        drafts = os.path.join(self.learn_dir, "drafts")
        rel = str(rel).replace("\\", "/")
        if rel.startswith(".claude/learn/drafts/"):
            rel = rel[len(".claude/learn/drafts/"):]
        if rel.startswith("/") or ".." in rel.split("/"):
            raise LearnError("bad_path", "drafts are paths under .claude/learn/drafts/")
        path = os.path.realpath(os.path.join(drafts, rel))
        if not path.startswith(os.path.realpath(drafts) + os.sep):
            raise LearnError("bad_path", "drafts are paths under .claude/learn/drafts/")
        return path

    def _validate_charter(self, b, c):
        for k in ("target", "goal", "finish_line", "authorization", "channels", "env"):
            if not c.get(k):
                raise LearnError("bad_charter", "charter field '%s' is required" % k)
        if c["env"] not in ("sandbox", "production"):
            raise LearnError("bad_charter", "env must be sandbox or production")
        allowed = set(b.manifest()["rasa"]["learned"]["channels"])
        for name, cfg in c["channels"].items():
            if name not in allowed:
                raise LearnError("bad_charter", "channel %s was not declared when the brain was created" % name)
            if name == "shell":
                t = cfg.get("target", "")
                if not os.path.isabs(t) or not os.path.isfile(t):
                    raise LearnError("bad_charter", "shell.target must be an absolute path to an existing file")
            if name == "http" and not str(cfg.get("base_url", "")).startswith(("http://", "https://")):
                raise LearnError("bad_charter", "http.base_url must be an http(s) URL")
        ceiling = (c.get("principals") or {}).get("agent_ceiling", "bounded")
        if ceiling not in ("observe", "reversible", "bounded"):
            raise LearnError("bad_charter", "agent_ceiling must be observe, reversible or bounded")

    def op_charter_submit(self, principal, args):
        b = self.brain(args.get("brain"))
        path = self._draft(args.get("draft"))
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        c = parse_charter(text)
        self._validate_charter(b, c)
        old = b.charter()
        render = ["CHARTER for brain %s (%s)" % (b.id, "amendment" if old else "first signature"),
                  "  env:            %s" % c["env"],
                  "  channels:       %s" % ", ".join(sorted(c["channels"]))]
        for name, cfg in sorted(c["channels"].items()):
            if name == "shell":
                render.append("  shell target:   %s" % cfg.get("target"))
                render.append("  shell env:      %s" % json.dumps(cfg.get("env") or {}, sort_keys=True))
                render.append("  production dir: %s" % cfg.get("production_dir"))
            if name == "http":
                render.append("  http base_url:  %s (allow_private=%s)" % (cfg.get("base_url"), cfg.get("allow_private", False)))
                render.append("  passive paths:  %s" % ", ".join(cfg.get("passive_paths") or []))
                render.append("  auth:           %s" % json.dumps(cfg.get("auth"), sort_keys=True))
        render.append("  agent ceiling:  %s · agent output: %s" % (
            (c.get("principals") or {}).get("agent_ceiling", "bounded"),
            (c.get("principals") or {}).get("agent_output", "tokenized")))
        render.append("  ladder:         %s" % json.dumps(ladder_params(c), sort_keys=True))
        model_text = "TARGET: %s\nGOAL: %s\nFINISH LINE: %s\nAUTHORIZATION: %s" % (
            c["target"], c["goal"], c["finish_line"], c["authorization"])
        iid = self.enqueue("charter", b.id, "\n".join(render),
                           {"text": text, "digest": sha256_hex(text)}, model_text=model_text)
        return {"queued": iid, "message": "waiting for the human to sign at the broker console"}

    def _apply_charter(self, it, answer=None, by="console"):
        b = self.brain(it["brain"])
        text = it["payload"]["text"]
        new = parse_charter(text)
        old = b.charter()
        st = replay(b.stamps())
        version = (st["charter"]["version"] + 1) if st["charter"] else 1
        txn = b.begin()
        txn.write("CHARTER.md", text)
        self._human_record(txn, it, by, {"charter_version": version, "digest": it["payload"]["digest"]})
        txn.add_stamp("charter", version=version, digest=it["payload"]["digest"], by="human:" + by)
        manifest = b.manifest()
        perms = set(manifest.get("permissions", []))
        if "shell" in new["channels"]:
            perms.add("shell:exec")
        if "http" in new["channels"]:
            perms.add("net:http")
        manifest["permissions"] = sorted(perms)
        txn.write_json("rasa.json", manifest)
        if old is None:
            txn.add_stamp("pass", rung=0)
        else:
            reasons = []
            if set(new["channels"]) - set(old["channels"]):
                txn.add_stamp("reopen", rung=1, cause="channel added")
                reasons.append("channel added")
            keys5 = ("principals", "env", "risk_ceiling", "bounds", "budgets", "auth")
            changed5 = any(new.get(k) != old.get(k) for k in keys5) or any(
                (new["channels"].get(n) or {}) != (old["channels"].get(n) or {}) for n in old["channels"])
            if changed5 and not reasons:
                txn.add_stamp("reopen", rung=5, cause="charter amendment")
                reasons.append("reopen 5")
            if new.get("finish_line") != old.get("finish_line") and not reasons:
                txn.add_stamp("reopen", rung=9, cause="finish line changed")
        self._finish(b, txn)
        self._channels = {k: v for k, v in self._channels.items() if k[0] != b.id}
        self._reindex()
        return {"charter_version": version}

    def op_status(self, principal, args):
        b = self.brain(args.get("brain"))
        comp = self.comp(b)
        charter = b.charter()
        acts = b.actions()
        out = {"brain": b.id, "name": b.name, "state": comp["state"], "rung": comp["rung"],
               "rung_name": RUNG_NAMES[comp["rung"]] if comp["rung"] >= 0 else "none",
               "working_on": comp["rung"] + 1, "controls": {}, "skills_passed": comp["skills"],
               "pending_items": [i["id"] for i in self.queue["items"]
                                 if i["brain"] == b.id and i["status"] == "pending"],
               "ladder": ladder_params(charter) if charter else None,
               "seal": "ok" if not b.verify_seal(self.pub_text) else "PROBLEM"}
        for cid, ctl in sorted(acts.get("controls", {}).items()):
            out["controls"][cid] = {"rung": comp["controls"].get(cid), "class": ctl.get("class"),
                                    "class_status": ctl.get("class_status")}
        return out

    # ---- ops: rungs 1-3 --------------------------------------------------------
    def _need_charter(self, b):
        if b.charter() is None:
            raise LearnError("no_charter", "sign the charter first (rung 0)")

    def op_locate(self, principal, args):
        b = self.brain(args.get("brain"))
        self._need_charter(b)
        self._verify(b)
        name = args.get("channel")
        res = self.channel(b, name).locate()
        txn = b.begin()
        rec = txn.add_record("observe", {"channel": name, "probe": "locate", "ok": bool(res.get("ok")),
                                         "result": res}, self._wr(self.comp(b)))
        self._finish(b, txn)
        return {"record": rec["id"], "result": res}

    def op_identify(self, principal, args):
        b = self.brain(args.get("brain"))
        self._need_charter(b)
        self._verify(b)
        name = args.get("channel")
        fp = self.channel(b, name).fingerprint()
        txn = b.begin()
        rec = txn.add_record("identify", {"channel": name, "fingerprint": fp}, self._wr(self.comp(b)))
        manifest = b.manifest()
        existing = [f for f in manifest["rasa"]["learned"].get("fingerprint", []) if f.get("channel") != name]
        manifest["rasa"]["learned"]["fingerprint"] = existing + [dict(f, channel=name) for f in fp]
        txn.write_json("rasa.json", manifest)
        self._finish(b, txn)
        return {"record": rec["id"], "fingerprint": fp}

    def op_observe(self, principal, args):
        b = self.brain(args.get("brain"))
        self._need_charter(b)
        self._verify(b)
        name = args.get("channel")
        nonce = "obs-" + new_token(6)
        probe = args.get("probe") or {}
        res = self.channel(b, name).observe(probe, nonce)
        ok = (res.get("exit") is not None) if name == "shell" else isinstance(res.get("status"), int)
        txn = b.begin()
        rec = txn.add_record("observe", {"channel": name, "probe": probe, "nonce": nonce, "ok": ok,
                                         "doc": bool(args.get("doc")), "result": res}, self._wr(self.comp(b)))
        self._finish(b, txn)
        return self._agent_view(principal, b.charter(), {"record": rec["id"], "result": res})

    def op_snapshot(self, principal, args):
        b = self.brain(args.get("brain"))
        self._need_charter(b)
        self._verify(b)
        name = args.get("channel")
        where = args.get("where", "sandbox")
        fields = self.channel(b, name).snapshot(where)
        txn = b.begin()
        rec = txn.add_record("snapshot", {"channel": name, "where": where, "digest": snap_digest(fields),
                                          "fields": fields}, self._wr(self.comp(b)))
        self._finish(b, txn)
        out = {"record": rec["id"], "digest": rec["digest"], "field_count": len(fields)}
        if args.get("show") or len(fields) <= 60:
            out["fields"] = fields
        return self._agent_view(principal, b.charter(), out)

    def op_reset(self, principal, args):
        b = self.brain(args.get("brain"))
        self._need_charter(b)
        self._verify(b)
        name = args.get("channel")
        res = self.channel(b, name).reset()
        txn = b.begin()
        rec = txn.add_record("reset", {"channel": name, "ok": bool(res.get("ok")), "result": res},
                             self._wr(self.comp(b)))
        self._finish(b, txn)
        return {"record": rec["id"], "result": res}

    def _idle_pairs(self, b, ids):
        if len(ids) % 2:
            raise LearnError("bad_evidence", "evidence is a list of snapshot ids in pairs: a1,b1,a2,b2,...")
        chain = b.chain()
        pos = {line["id"]: i for i, line in enumerate(chain)}
        pairs = []
        for a, z in zip(ids[0::2], ids[1::2]):
            ra, rz = b.record(a), b.record(z)
            if not ra or not rz or ra["kind"] != "snapshot" or rz["kind"] != "snapshot":
                raise LearnError("bad_evidence", "%s and %s must both be snapshot records" % (a, z))
            if ra["channel"] != rz["channel"] or ra["where"] != rz["where"] or pos[a] >= pos[z]:
                raise LearnError("bad_evidence", "a pair must be two snapshots of the same scope, in order")
            between = chain[pos[a] + 1:pos[z]]
            if any(line["kind"] in ("act-intent", "act-result", "reset", "skill-run") for line in between):
                raise LearnError("not_idle", "%s..%s is not an idle pair: something acted in between" % (a, z))
            pairs.append((ra["fields"], rz["fields"]))
        return pairs

    def op_schema_set(self, principal, args):
        b = self.brain(args.get("brain"))
        self._need_charter(b)
        self._verify(b)
        entry = {"match": args.get("match"), "cmp": args.get("cmp"), "tol": args.get("tol")}
        evidence = list(args.get("evidence") or [])
        pairs = self._idle_pairs(b, evidence)
        clean = validate_entry(entry, pairs)
        clean["evidence"] = evidence
        schema = b.schema()
        schema["fields"] = [f for f in schema["fields"] if f["match"] != clean["match"]] + [clean]
        txn = b.begin()
        txn.write_json("content/model/snapshot-schema.json", schema)
        comp = self.comp(b)
        if any(r >= 5 for r in comp["controls"].values()):
            txn.add_stamp("reopen", rung=3, cause="snapshot schema changed after it was signed")
        self._finish(b, txn)
        return {"schema": schema}

    # ---- ops: controls and classes ---------------------------------------------
    def op_control_add(self, principal, args):
        b = self.brain(args.get("brain"))
        self._need_charter(b)
        self._verify(b)
        c = dict(args.get("control") or {})
        cid = c.get("id")
        if not isinstance(cid, str) or not CONTROL_ID_RE.match(cid):
            raise LearnError("bad_control", "control ids are dotted lowercase, e.g. vault.add")
        charter = b.charter()
        if c.get("channel") not in charter["channels"]:
            raise LearnError("bad_control", "control.channel must be a chartered channel")
        params = c.get("params") or {}
        for pname, spec in params.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", pname):
                raise LearnError("bad_control", "parameter names are lowercase identifiers")
            if spec.get("type", "string") not in ("string", "integer", "boolean", "enum"):
                raise LearnError("bad_control", "parameter types: string, integer, boolean, enum")
        if c["channel"] == "shell":
            argv = c.get("argv")
            if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
                raise LearnError("bad_control", "shell controls need an argv template (list of strings)")
            for el in argv:
                for name in re.findall(r"\{([a-z][a-z0-9_]*)\}", el):
                    if el != "{%s}" % name:
                        raise LearnError("bad_control", "a placeholder must be a whole argv element")
                    if name not in params:
                        raise LearnError("bad_control", "placeholder {%s} has no parameter spec" % name)
        else:
            if c.get("method", "GET").upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"):
                raise LearnError("bad_control", "unsupported HTTP method")
            if not str(c.get("path", "")).startswith("/"):
                raise LearnError("bad_control", "http controls need a path template starting with /")
        ev = c.get("existence") or []
        if not ev:
            raise LearnError("bad_control", "cite at least one observation showing the control exists (existence)")
        for oid in ev:
            r = b.record(oid)
            if not r or r["kind"] not in ("observe", "human"):
                raise LearnError("bad_control", "existence must cite observe or human records: %s" % oid)
        acts = b.actions()
        prev = acts["controls"].get(cid)
        c["class"] = prev.get("class") if prev else None
        c["class_status"] = "none" if not prev else prev.get("class_status", "none")
        for k in ("undo", "bounds", "category"):
            if prev and k in prev:
                c[k] = prev[k]
        acts["controls"][cid] = c
        txn = b.begin()
        txn.write_json("content/model/actions.json", acts)
        comp = self.comp(b)
        if prev and comp["controls"].get(cid, 0) >= 4:
            txn.add_stamp("reopen", rung=4, control=cid, cause="control definition changed")
            c["class_status"] = "none"
            txn.write_json("content/model/actions.json", acts)
        self._finish(b, txn, actions=acts)
        return {"control": cid, "status": "added" if not prev else "updated"}

    def op_class_propose(self, principal, args):
        b = self.brain(args.get("brain"))
        self._verify(b)
        cid = args.get("control")
        cls = args.get("class")
        acts = b.actions()
        ctl = acts["controls"].get(cid)
        if not ctl:
            raise LearnError("unknown_control", "no such control: %s" % cid)
        if cls not in CLASSES or cls == "reversible":
            raise LearnError("bad_class", "propose one of: observe, reversible-candidate, bounded, irreversible "
                             "(reversible is earned at rung 6 by verifying the undo)")
        cat = args.get("category")
        if cat and cat in NEVER_REVERSIBLE and cls in ("reversible-candidate",):
            raise LearnError("never_reversible", "%s actions are never reversible" % cat)
        if cls == "reversible-candidate":
            undo = args.get("undo")
            if not undo or undo not in acts["controls"]:
                raise LearnError("bad_class", "a reversible-candidate names its undo control (an existing control)")
            ctl["undo"] = undo
        if cls == "bounded" and not (ctl.get("bounds") or args.get("bounds")):
            raise LearnError("bad_class", "a bounded control needs typed bounds (learn bounds ...)")
        if args.get("bounds") is not None:
            ctl["bounds"] = self._check_bounds_spec(ctl, args["bounds"])
        was_approved = ctl.get("class_status") == "approved"
        ctl["class"] = cls
        ctl["class_status"] = "proposed"
        if cat:
            ctl["category"] = safe_text(cat, 32)
        txn = b.begin()
        txn.write_json("content/model/actions.json", acts)
        if was_approved:
            txn.add_stamp("reopen", rung=5, control=cid, cause="class changed")
        self._finish(b, txn, actions=acts)
        return {"control": cid, "class": cls, "status": "proposed (approved by the human at rung 5)"}

    def _check_bounds_spec(self, ctl, bounds):
        out = []
        for p in bounds or []:
            kind = p.get("kind")
            if kind not in ("range", "enum", "path_under", "path_not_under", "rate"):
                raise LearnError("bad_bounds", "bound kinds: range, enum, path_under, path_not_under, rate")
            if kind != "rate" and p.get("param") not in (ctl.get("params") or {}):
                raise LearnError("bad_bounds", "bound names an unknown parameter")
            if kind == "rate" and not (isinstance(p.get("n"), int) and isinstance(p.get("window_s"), (int, float))):
                raise LearnError("bad_bounds", "rate bounds need n and window_s")
            out.append(p)
        return out

    def op_bounds_propose(self, principal, args):
        b = self.brain(args.get("brain"))
        self._verify(b)
        acts = b.actions()
        cid = args.get("control")
        ctl = acts["controls"].get(cid)
        if not ctl:
            raise LearnError("unknown_control", "no such control")
        ctl["bounds"] = self._check_bounds_spec(ctl, args.get("bounds"))
        was = ctl.get("class_status") == "approved"
        if was:
            ctl["class_status"] = "proposed"
        txn = b.begin()
        txn.write_json("content/model/actions.json", acts)
        if was:
            txn.add_stamp("reopen", rung=5, control=cid, cause="bounds changed")
        self._finish(b, txn, actions=acts)
        return {"control": cid, "bounds": ctl["bounds"]}

    # ---- ops: facts ------------------------------------------------------------
    def op_fact(self, principal, args):
        b = self.brain(args.get("brain"))
        self._verify(b)
        f = args.get("fact") or {}
        if f.get("relation") not in FACT_RELATIONS:
            raise LearnError("bad_fact", "relation must be one of: " + ", ".join(FACT_RELATIONS))
        if not f.get("subject") or "value" not in f:
            raise LearnError("bad_fact", "facts need subject, relation, value and cites")
        cites = f.get("cites") or []
        if not cites:
            raise LearnError("bad_fact", "no fact without an observation: cite at least one record")
        kinds = []
        resolved = []
        for oid in cites:
            r = b.record(oid)
            if not r:
                raise LearnError("bad_fact", "unknown record: %s" % oid)
            line = next(x for x in b.chain() if x["id"] == oid)
            resolved.append({"brain": "self", "obs": oid, "hash": line["hash"]})
            kinds.append("doc" if (r["kind"] == "observe" and r.get("doc")) else r["kind"])
        if any(k in ("act-result", "snapshot", "skill-run") for k in kinds):
            best = "measured"
        elif "human" in kinds:
            best = "human"
        elif "doc" in kinds:
            best = "doc"
        else:
            best = "inferred"
        fact = {"id": "fact-%04d" % (len(b.facts()) + 1), "subject": safe_text(f["subject"], 120),
                "relation": f["relation"], "value": f["value"], "tolerance": f.get("tolerance"),
                "cites": resolved, "best_source": best,
                "status": "confirmed" if best in ("measured", "human") else "hypothesis",
                "origin_rung": self._wr(self.comp(b)), "t": now_iso()}
        txn = b.begin()
        txn.append_jsonl("content/model/facts.jsonl", fact)
        self._finish(b, txn)
        return fact

    # ---- ops: acts -------------------------------------------------------------
    def _evaluate_prediction(self, predict, diffs, before, after):
        if not predict:
            return None, None
        if predict.get("no_change"):
            return (len(diffs) == 0), False
        changed = {d["field"]: d for d in diffs}
        ok = True
        for exp in predict.get("expect", []):
            field = exp.get("field")
            d = changed.get(field)
            if "delta" in exp:
                a, z = before.get(field, 0), after.get(field, 0)
                if not isinstance(a, (int, float)) or not isinstance(z, (int, float)):
                    ok = False
                elif abs((z - a) - exp["delta"]) > float(exp.get("tol", 0)):
                    ok = False
            elif "eq" in exp:
                if after.get(field) != exp["eq"]:
                    ok = False
            elif exp.get("changes"):
                if not d:
                    ok = False
            elif exp.get("absent"):
                if field in after:
                    ok = False
        if predict.get("exclusive"):
            expected = {e.get("field") for e in predict.get("expect", [])}
            if set(changed) - expected:
                ok = False
        return ok, True

    def _act(self, b, principal, cid, args, where, predict=None, undo_of=None, approval_id=None,
             confirm_ok=False, via="learn", on_behalf_of=None):
        charter = b.charter()
        if charter is None:
            raise LearnError("no_charter", "sign the charter first")
        self._verify(b)
        acts = b.actions()
        ctl = acts["controls"].get(cid)
        comp = self.comp(b)
        crung = comp["controls"].get(cid, comp["brain_low"])
        ch = self.channel(b, ctl["channel"]) if ctl else None
        restorable = bool(ch and ch.restorable(where))
        args = self._detokenize(args or {})
        approval = None
        if approval_id:
            approval = next((a for a in b.approvals() if a["id"] == approval_id), None)
            if not approval or approval["control"] != cid or approval["args_sha"] != args_sha(args) \
                    or approval.get("uses", 0) >= approval.get("max_uses", 1) \
                    or time.time() > approval.get("expires_ts", 0):
                raise LearnError("bad_approval", "approval does not match this control and these exact arguments, "
                                 "or is used up / expired")
            msg = canon({k: v for k, v in approval.items() if k not in ("sig", "uses")})
            if not self.keys.mac(msg) == approval.get("sig"):
                raise LearnError("bad_approval", "approval signature invalid")
        budgets = charter.get("budgets") or {}
        if budgets.get("acts") and sum(1 for x in b.chain() if x["kind"] == "act-intent") >= budgets["acts"]:
            raise LearnError("budget", "the charter's act budget is used up; amend the charter to raise it")
        wire = None
        try:
            if ctl is not None:
                # render + validate the wire request first: smuggled arguments are refused before anything
                # is journalled or sent (B-03)
                wire = ch.render(ctl, args)
            decision = decide(control_id=cid, control=ctl, control_rung=crung, principal=principal, where=where,
                              restorable=restorable, charter=charter, approval=approval, confirm_ok=confirm_ok,
                              halted=self.halted, suspended=replay(b.stamps())["suspended"])
            if ctl.get("bounds"):
                root = getattr(ch, "sandbox_dir", None) if where == "sandbox" else getattr(ch, "production_dir", None)
                check_bounds(ctl, args, ctl["bounds"], root)
                for pred in ctl["bounds"]:
                    if pred.get("kind") == "rate":
                        unit = sha256_hex(canon(ch.live_unit()))
                        self.rates.check_and_add((unit, cid), pred["n"], pred["window_s"])
            live = ch.live_unit()
            recorded = {f["field"]: f["value"] for f in b.manifest()["rasa"]["learned"].get("fingerprint", [])
                        if f.get("strength") == "unit" and f.get("channel") == ctl["channel"]}
            for k, v in recorded.items():
                if k in live and str(live[k]) != str(v):
                    raise LearnError("fingerprint_mismatch", "the live target is not the one this brain learned "
                                     "(%s changed); acts are refused until it is re-identified" % k)
        except LearnError as e:
            txn = b.begin()
            txn.add_record("guard-deny", {"control": cid, "args_sha": args_sha(args), "where": where,
                                          "principal": principal["kind"], "reason": e.code, "via": via},
                           crung + 1)
            self._finish(b, txn)
            raise
        nonce = "act-" + new_token(6)
        pre = ch.snapshot(where)
        txn = b.begin()
        if predict:
            txn.add_record("prediction", {"control": cid, "args_sha": args_sha(args), "predict": predict}, crung + 1)
        intent = txn.add_record("act-intent", {"control": cid, "args": args, "args_sha": args_sha(args),
                                               "wire": wire,
                                               "where": where, "nonce": nonce, "principal": principal["kind"],
                                               "principal_id": principal.get("id"), "on_behalf_of": on_behalf_of,
                                               "decision": decision, "via": via}, crung + 1)
        if approval:
            approvals = b.approvals()
            for a in approvals:
                if a["id"] == approval["id"]:
                    a["uses"] = a.get("uses", 0) + 1
            txn.write(".state/approvals.jsonl", "".join(json.dumps(a, sort_keys=True) + "\n" for a in approvals))
        self._finish(b, txn)
        try:
            result = ch.act(ctl, args, where, nonce)
            error = None
        except LearnError as e:
            result, error = None, e.to_dict()
        post = ch.snapshot(where)
        schema = b.schema()
        diffs = compare(pre, post, schema)
        pred_ok, nonnull = self._evaluate_prediction(predict, diffs, pre, post)
        undo_verified = None
        forward_control = None
        if undo_of:
            fwd = b.record(undo_of)
            if not fwd or fwd["kind"] != "act-result":
                raise LearnError("bad_undo", "undo_of must cite the forward act-result")
            forward_control = fwd["control"]
            undo_verified = (compare(fwd["pre"], post, schema) == [])
        ok = error is None and (result.get("exit") == 0 if ctl["channel"] == "shell"
                                else (isinstance(result.get("status"), int) and result["status"] < 400))
        txn = b.begin()
        res_rec = txn.add_record("act-result", {
            "intent": intent["id"], "control": cid, "args_sha": args_sha(args), "args": args, "where": where,
            "ok": ok, "error": error, "result": result, "pre": pre, "post": post, "diff": diffs,
            "prediction_ok": pred_ok, "prediction_nonnull": nonnull, "undo_of": undo_of,
            "undo_verified": undo_verified, "forward_control": forward_control,
            "principal": principal["kind"], "via": via}, crung + 1)
        bump = None
        note = None
        if pred_ok is False:
            txn.append_jsonl("content/model/findings.jsonl", {
                "id": "find-%s" % res_rec["id"], "control": cid, "kind": "prediction-miss",
                "record": res_rec["id"], "status": "open", "t": now_iso()})
        if undo_of and undo_verified is False:
            fctl = acts["controls"].get(forward_control)
            if fctl and fctl.get("class") in ("reversible-candidate", "reversible"):
                fctl["class"] = "irreversible"
                fctl["class_status"] = "proposed"
                txn.write_json("content/model/actions.json", acts)
                txn.append_jsonl("content/model/findings.jsonl", {
                    "id": "find-%s" % res_rec["id"], "control": forward_control, "kind": "undo-failed",
                    "record": res_rec["id"], "status": "open", "t": now_iso()})
                txn.add_stamp("reopen", rung=5, control=forward_control, cause="undo failed")
                txn.add_stamp("suspend", cause="undo of %s failed; reclassified irreversible" % forward_control)
                bump, note = "major", "undo of %s failed: reclassified irreversible" % forward_control
        self._finish(b, txn, bump=bump, note=note, actions=acts)
        out = {"record": res_rec["id"], "ok": ok, "error": error, "result": result, "diff": diffs[:200],
               "diff_count": len(diffs), "prediction_ok": pred_ok, "undo_verified": undo_verified}
        return out

    def op_act(self, principal, args):
        b = self.brain(args.get("brain"))
        with self.lock:
            out = self._act(b, principal, args.get("control"), args.get("args") or {}, args.get("where", "sandbox"),
                            predict=args.get("predict"), undo_of=args.get("undo_of"),
                            approval_id=args.get("approval"))
        return self._agent_view(principal, b.charter(), out)

    def op_approval_request(self, principal, args):
        b = self.brain(args.get("brain"))
        self._verify(b)
        cid = args.get("control")
        ctl = b.actions()["controls"].get(cid)
        if not ctl:
            raise LearnError("unknown_control", "no such control")
        cargs = self._detokenize(args.get("args") or {})
        ch = self.channel(b, ctl["channel"])
        rendered = ch.render(ctl, cargs)
        render = ["APPROVAL for an irreversible (or unclassified) act",
                  "  brain:    %s" % b.id, "  control:  %s (class %s, %s)" % (cid, ctl.get("class"), ctl.get("class_status")),
                  "  where:    %s" % args.get("where", "sandbox"),
                  "  request:  %s" % json.dumps(rendered, sort_keys=True)[:500],
                  "  args sha: %s" % args_sha(cargs), "  valid:    one use, 1 hour"]
        iid = self.enqueue("approval", b.id, "\n".join(render),
                           {"control": cid, "args_sha": args_sha(cargs), "where": args.get("where", "sandbox")},
                           model_text="REASON (model-written): %s" % str(args.get("reason", ""))[:500])
        return {"queued": iid}

    def _apply_approval(self, it, answer=None, by="console"):
        b = self.brain(it["brain"])
        p = it["payload"]
        token = {"id": "apr-%s" % it["id"][2:], "brain": b.name, "control": p["control"], "args_sha": p["args_sha"],
                 "where": p["where"], "max_uses": 1, "uses": 0, "expires": now_iso(),
                 "expires_ts": time.time() + 3600, "by": "human:" + by}
        token["sig"] = self.keys.mac(canon({k: v for k, v in token.items() if k not in ("sig", "uses")}))
        txn = b.begin()
        txn.append_jsonl(".state/approvals.jsonl", token)
        self._human_record(txn, it, by, {"approval": token["id"]})
        self._finish(b, txn)
        return {"approval": token["id"]}

    def op_ask(self, principal, args):
        b = self.brain(args.get("brain"))
        q = str(args.get("question", ""))[:1000]
        choices = [safe_text(c, 60) for c in (args.get("choices") or [])][:8]
        render = "QUESTION from the model about brain %s%s" % (
            b.id, ("\n  choices: " + " | ".join(choices)) if choices else "")
        iid = self.enqueue("question", b.id, render, {"choices": choices}, model_text="QUESTION: " + q)
        return {"queued": iid}

    def _apply_question(self, it, answer=None, by="console"):
        b = self.brain(it["brain"])
        txn = b.begin()
        rec = self._human_record(txn, it, by, {"answer": str(answer or "")[:2000]})
        self._finish(b, txn)
        return {"answer": answer, "record": rec["id"]}

    def op_item(self, principal, args):
        it = self.item(args.get("item"))
        return {k: it.get(k) for k in ("id", "kind", "brain", "status", "result")}

    def op_queue(self, principal, args):
        return [{k: it.get(k) for k in ("id", "kind", "brain", "status", "created")}
                for it in self.queue["items"] if it["status"] == "pending"]

    def op_records(self, principal, args):
        b = self.brain(args.get("brain"))
        kind = args.get("kind")
        out = []
        for line in b.chain()[::-1]:
            if kind and line["kind"] != kind:
                continue
            rec = b.record_by_hash(line["hash"]) or {}
            short = {k: rec.get(k) for k in ("id", "kind", "t", "channel", "control", "probe", "ok",
                                             "prediction_ok", "undo_verified", "reason", "skill")
                     if rec.get(k) is not None}
            out.append(short)
            if len(out) >= int(args.get("last", 20)):
                break
        return self._agent_view(principal, b.charter(), out)

    def op_record(self, principal, args):
        b = self.brain(args.get("brain"))
        rec = b.record(args.get("record"))
        if not rec:
            raise LearnError("no_record", "no such record")
        return self._agent_view(principal, b.charter(), rec)

    # ---- ops: climbing -----------------------------------------------------------
    def op_climb(self, principal, args):
        b = self.brain(args.get("brain"))
        self._need_charter(b)
        self._verify(b)
        with self.lock:
            if args.get("skill"):
                return self._climb_skill(b, args["skill"])
            return self._climb(b, args.get("control"))

    def _records_by(self, b):
        recs = b.records()
        return recs

    def _climb(self, b, control=None):
        comp = self.comp(b)
        charter = b.charter()
        P = ladder_params(charter)
        recs = self._records_by(b)
        channels = sorted(charter["channels"])
        brain_low = comp["brain_low"]
        if brain_low < 3:
            r = brain_low + 1
            missing = []
            if r == 1:
                for c in channels:
                    if not any(x["kind"] == "observe" and x.get("probe") == "locate" and x.get("channel") == c
                               and x.get("ok") for x in recs):
                        missing.append("locate the %s channel (learn locate)" % c)
            elif r == 2:
                for c in channels:
                    if not any(x["kind"] == "identify" and x.get("channel") == c for x in recs):
                        missing.append("identify the %s channel (learn identify)" % c)
            elif r == 3:
                for c in channels:
                    ch = self.channel(b, c)
                    n_ok = sum(1 for x in recs if x["kind"] == "observe" and x.get("channel") == c
                               and x.get("probe") != "locate" and x.get("ok"))
                    if n_ok < P["N"]:
                        missing.append("%s: %d/%d successful passive probes" % (c, n_ok, P["N"]))
                    snaps = [x for x in recs if x["kind"] == "snapshot" and x.get("channel") == c
                             and x.get("where") == "sandbox"]
                    idle_ok = False
                    if len(snaps) >= 2:
                        try:
                            pairs = self._idle_pairs(b, [snaps[-2]["id"], snaps[-1]["id"]])
                            idle_ok = compare(pairs[0][0], pairs[0][1], b.schema()) == []
                        except LearnError:
                            idle_ok = False
                    if not idle_ok:
                        missing.append("%s: take two idle sandbox snapshots in a row that compare equal under "
                                       "the snapshot schema (learn snapshot; declare volatile fields with "
                                       "learn schema set)" % c)
                    if c == "shell" or (c == "http" and charter["channels"][c].get("reset")):
                        if not any(x["kind"] == "reset" and x.get("channel") == c and x.get("ok") for x in recs):
                            missing.append("%s: verify reset once (learn reset)" % c)
            if missing:
                return {"passed": False, "working_on": r, "rung_name": RUNG_NAMES[r], "missing": missing}
            txn = b.begin()
            if r == 2:
                related = [i for i in self.op_brains(None, {}) if i["id"] != b.id]
                txn.add_record("recall", {"related": [{"id": i["id"], "type": i["type"], "channels": i["channels"]}
                                                      for i in related]}, r)
            txn.add_stamp("pass", rung=r)
            self._finish(b, txn)
            self._reindex()
            return {"passed": True, "rung": r, "rung_name": RUNG_NAMES[r]}

        acts = b.actions()
        controls = acts["controls"]
        if not controls:
            return {"passed": False, "working_on": 4, "rung_name": "Map",
                    "missing": ["add controls with existence evidence (learn control add)"]}
        targets = [control] if control else sorted(controls)
        if not control and min(comp["controls"][c] for c in targets) >= 5:
            # approved-irreversible controls stop at rung 5 and are out of scope from here on
            targets = [c for c in targets if c in comp["in_scope"]] or targets
        lowest = min(comp["controls"][c] for c in targets)
        r = lowest + 1
        if r == 4:
            todo = [c for c in targets if comp["controls"][c] == 3]
            return self._queue_inventory(b, todo, acts)
        if r == 5:
            todo = [c for c in targets if comp["controls"][c] == 4]
            return self._queue_classify(b, todo, acts)
        if r in (6, 7, 8):
            results = []
            txn = b.begin()
            passed_any = False
            for c in targets:
                if comp["controls"][c] != r - 1:
                    continue
                ctl = controls[c]
                if ctl.get("class") == "irreversible":
                    results.append({"control": c, "passed": False,
                                    "missing": ["irreversible controls stop at rung 5; they are exposed only "
                                                "as approval-required operations"]})
                    continue
                ok, missing, extra = self._gate_control(b, recs, c, ctl, r, P)
                if ok:
                    txn.add_stamp("pass", rung=r, control=c, **extra)
                    if r == 6 and ctl.get("class") == "reversible-candidate":
                        ctl["class"] = "reversible"
                        txn.write_json("content/model/actions.json", acts)
                    passed_any = True
                results.append({"control": c, "passed": ok, "rung": r, "missing": missing})
            if passed_any:
                self._finish(b, txn, actions=acts)
                self._reindex()
            return {"working_on": r, "rung_name": RUNG_NAMES[r], "controls": results}
        if r >= 9:
            if comp["rung"] >= 9:
                return {"passed": True, "rung": 9, "message": "already graduated; rung 10 (Maintain) is a state"}
            return self._queue_task(b, comp, acts)
        return {"passed": False, "working_on": r}

    def _gate_control(self, b, recs, c, ctl, r, P):
        cls = ctl.get("class")
        results = [x for x in recs if x["kind"] == "act-result" and x.get("control") == c]
        sandbox_res = [x for x in results if x.get("where") == "sandbox"]
        if r == 6:
            if cls == "observe":
                n = sum(1 for x in sandbox_res if x["ok"] and not x["diff"])
                return n >= P["N"], ([] if n >= P["N"] else ["%d/%d sandbox runs with no state change" % (n, P["N"])]), {}
            if cls in ("reversible-candidate", "reversible"):
                n = sum(1 for x in recs if x["kind"] == "act-result" and x.get("forward_control") == c
                        and x.get("undo_verified"))
                fails = sum(1 for x in recs if x["kind"] == "act-result" and x.get("forward_control") == c
                            and x.get("undo_verified") is False)
                if fails:
                    return False, ["an undo failed; the control was reclassified"], {}
                return n >= P["N"], ([] if n >= P["N"] else [
                    "%d/%d verified undo pairs (act it, then act %s with --undo-of <act-result id>)"
                    % (n, P["N"], ctl.get("undo"))]), {}
            if cls == "bounded":
                n = sum(1 for x in sandbox_res if x["ok"])
                return n >= P["N"], ([] if n >= P["N"] else ["%d/%d successful sandbox runs" % (n, P["N"])]), {}
            return False, ["class not approved"], {}
        if r == 7:
            open_f = [f for f in b.findings() if f.get("control") == c and f.get("status") == "open"]
            trials = [x for x in results if x.get("prediction_ok") is not None
                      and (x.get("prediction_nonnull") or cls == "observe")]
            succ = sum(1 for x in trials if x["prediction_ok"])
            lb, ub = wilson(succ, len(trials))
            distinct = len({x["args_sha"] for x in trials})
            missing = []
            if len(trials) < P["M"]:
                missing.append("%d/%d predicted trials (act with --predict)" % (len(trials), P["M"]))
            if lb < P["wilson_lb"]:
                missing.append("prediction accuracy lower bound %.2f < %.2f (%d/%d correct)"
                               % (lb, P["wilson_lb"], succ, len(trials)))
            if (ctl.get("params") and distinct < 2):
                missing.append("predictions must cover at least 2 distinct argument sets")
            if open_f:
                missing.append("%d open finding(s) for this control" % len(open_f))
            return not missing, missing, {"metrics": {"trials": len(trials), "correct": succ,
                                                      "wilson_lb": round(lb, 4)}}
        if r == 8:
            n = sum(1 for x in results if x.get("working_rung", 0) >= 8 and x["ok"]
                    and x.get("prediction_ok") in (True, None))
            return n >= P["K"], ([] if n >= P["K"] else ["%d/%d clean runs at rung 8" % (n, P["K"])]), {}
        return False, ["unknown rung"], {}

    def _queue_inventory(self, b, todo, acts):
        lines = ["INVENTORY for brain %s — is this the complete set of controls in scope?" % b.id]
        for c in todo:
            ctl = acts["controls"][c]
            if ctl["channel"] == "shell":
                lines.append("  %-28s shell argv %s" % (c, json.dumps(ctl["argv"])))
            else:
                lines.append("  %-28s %s %s" % (c, ctl.get("method", "GET"), ctl.get("path")))
        iid = self.enqueue("inventory", b.id, "\n".join(lines), {"controls": todo})
        return {"passed": False, "working_on": 4, "queued": iid,
                "message": "the human co-signs the control inventory at the console"}

    def _apply_inventory(self, it, answer=None, by="console"):
        b = self.brain(it["brain"])
        txn = b.begin()
        self._human_record(txn, it, by)
        for c in it["payload"]["controls"]:
            txn.add_stamp("pass", rung=4, control=c)
        self._finish(b, txn)
        self._reindex()
        return {"passed": it["payload"]["controls"]}

    def _queue_classify(self, b, todo, acts):
        missing = []
        for c in todo:
            ctl = acts["controls"][c]
            if ctl.get("class_status") not in ("proposed", "approved") or not ctl.get("class"):
                missing.append("%s: propose a class (learn class)" % c)
        if missing:
            return {"passed": False, "working_on": 5, "missing": missing}
        schema = b.schema()
        lines = ["CLASSIFY for brain %s — approve these risk classes" % b.id]
        for c in todo:
            ctl = acts["controls"][c]
            extra = ""
            if ctl.get("undo"):
                extra += " undo=%s" % ctl["undo"]
            if ctl.get("bounds"):
                extra += " bounds=%s" % json.dumps(ctl["bounds"], sort_keys=True)
            lines.append("  %-28s %s%s" % (c, ctl["class"], extra))
        lines.append("  snapshot schema: %d declared field rule(s), digest %s"
                     % (len(schema["fields"]), sha256_hex(canon(schema))[:12]))
        lines.append("  By approving you also attest that the reversible candidates have no effects outside")
        lines.append("  the snapshot (no messages sent, no money moved, nothing published).")
        iid = self.enqueue("classify", b.id, "\n".join(lines),
                           {"controls": todo, "schema_sha": sha256_hex(canon(schema))})
        return {"passed": False, "working_on": 5, "queued": iid,
                "message": "the human approves the classification at the console"}

    def _apply_classify(self, it, answer=None, by="console"):
        b = self.brain(it["brain"])
        acts = b.actions()
        txn = b.begin()
        self._human_record(txn, it, by, {"schema_sha": it["payload"]["schema_sha"]})
        for c in it["payload"]["controls"]:
            acts["controls"][c]["class_status"] = "approved"
            txn.add_stamp("pass", rung=5, control=c, schema_sha=it["payload"]["schema_sha"])
        txn.write_json("content/model/actions.json", acts)
        self._finish(b, txn, actions=acts)
        self._reindex()
        return {"approved": it["payload"]["controls"]}

    def _exposure(self, b, comp, acts):
        ops = []
        taken = set()
        for c in sorted(acts["controls"]):
            ctl = acts["controls"][c]
            if ctl.get("class_status") != "approved":
                continue
            if ctl["class"] != "irreversible" and comp["controls"].get(c, 0) < 7:
                continue
            op = ident_from(c, taken)
            taken.add(op)
            params = {}
            ptaken = set()
            for pname, spec in (ctl.get("params") or {}).items():
                pid = ident_from(pname, ptaken)
                ptaken.add(pid)
                t = spec.get("type", "string")
                params[pid] = {"type": t, "wire": pname, "required": spec.get("required", True)}
                if t == "integer":
                    params[pid].update({k: spec[k] for k in ("min", "max") if k in spec})
            ops.append({"op": op, "kind": "control", "control": c, "class": ctl["class"],
                        "approval_required": ctl["class"] == "irreversible", "params": params})
        for s in comp["skills"]:
            meta = b.skills().get(s, {})
            op = ident_from("skill_" + s, taken)
            taken.add(op)
            params = {}
            for pname, spec in (meta.get("params") or {}).items():
                pid = ident_from(pname)
                params[pid] = {"type": spec.get("type", "string"), "wire": pname,
                               "required": spec.get("required", True)}
            ops.append({"op": op, "kind": "skill", "skill": s, "class": "bounded",
                        "approval_required": False, "params": params})
        return ops

    def _queue_task(self, b, comp, acts):
        charter = b.charter()
        ops = self._exposure(b, comp, acts)
        lines = ["TASK SIGN-OFF for brain %s — rung 9 (graduation)" % b.id,
                 "  Confirm the charter's finish line is met on the real target.",
                 "  Exposure through the bridge (CLI, MCP, library):"]
        for o in ops:
            lines.append("    %-32s %s%s" % (o["op"], o["class"], " (approval required)" if o["approval_required"] else ""))
        pr = charter.get("principals") or {}
        lines.append("  Principal ceilings: agent=%s, agent_output=%s" % (pr.get("agent_ceiling", "bounded"),
                                                                       pr.get("agent_output", "tokenized")))
        skill_text = indexmod.skill_md(b.id, ops)
        lines.append("  Generated SKILL.md digest: %s" % sha256_hex(skill_text)[:12])
        iid = self.enqueue("task", b.id, "\n".join(lines), {"ops": ops, "skill_sha": sha256_hex(skill_text)},
                           model_text="FINISH LINE (from charter): %s" % charter.get("finish_line"))
        return {"passed": False, "working_on": 9, "queued": iid,
                "message": "the human signs the task and approves bridge exposure at the console"}

    def _apply_task(self, it, answer=None, by="console"):
        b = self.brain(it["brain"])
        ops = it["payload"]["ops"]
        manifest = b.manifest()
        manifest["capabilities"] = sorted({"%s.%s" % (b.id, o["op"]) for o in ops})
        bridge = {"schema": "rasa.module.learn/bridge-0.1", "brain": manifest["name"], "brain_id": b.id,
                  "ops": ops, "generated": now_iso()}
        txn = b.begin()
        self._human_record(txn, it, by, {"exposed": [o["op"] for o in ops]})
        txn.write_json("rasa.json", manifest)
        txn.write_json("content/bridge/manifest.json", bridge)
        txn.add_stamp("pass", rung=9, exposed={o["op"]: o.get("control") or ("skill:" + o["skill"]) for o in ops},
                      skill_sha=it["payload"]["skill_sha"])
        self._finish(b, txn, bump="minor", note="graduated: rung 9 signed, %d operations exposed" % len(ops))
        indexmod.write_skill(self.project, b.id, ops)
        self._reindex()
        return {"graduated": True, "ops": [o["op"] for o in ops]}

    # ---- skills -------------------------------------------------------------------
    def _lint_skill(self, src, meta, acts):
        try:
            tree = ast.parse(src)
        except SyntaxError as e:
            raise LearnError("bad_skill", "skill.py does not parse: %s" % e)
        has_run = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name.split(".")[0] for a in node.names] if isinstance(node, ast.Import) \
                    else [(node.module or "").split(".")[0]]
                for n in names:
                    if n not in SKILL_IMPORTS:
                        raise LearnError("bad_skill", "import not allowed in skills: %s" % n)
            if isinstance(node, ast.Name) and node.id in SKILL_FORBIDDEN_NAMES:
                raise LearnError("bad_skill", "name not allowed in skills: %s" % node.id)
            if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
                raise LearnError("bad_skill", "dunder attribute access not allowed in skills")
            if isinstance(node, ast.FunctionDef) and node.name == "run":
                has_run = True
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "act":
                if not node.args or not isinstance(node.args[0], ast.Constant):
                    raise LearnError("bad_skill", "ctx.act's first argument must be a literal control id")
                if node.args[0].value not in meta.get("uses_actions", []):
                    raise LearnError("bad_skill", "ctx.act(%r) is not listed in skill.json uses_actions"
                                     % node.args[0].value)
        if not has_run:
            raise LearnError("bad_skill", "skill.py must define run(ctx, **args)")
        for a in meta.get("uses_actions", []):
            if a not in acts["controls"]:
                raise LearnError("bad_skill", "uses_actions names an unknown control: %s" % a)

    def op_skill_submit(self, principal, args):
        b = self.brain(args.get("brain"))
        self._verify(b)
        d = self._draft(args.get("draft"))
        name = os.path.basename(d.rstrip("/"))
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name):
            raise LearnError("bad_skill", "skill folder names are lowercase identifiers")
        with open(os.path.join(d, "skill.py"), "r", encoding="utf-8") as f:
            src = f.read()
        meta = read_json(os.path.join(d, "skill.json"))
        if not isinstance(meta, dict):
            raise LearnError("bad_skill", "skill.json missing or not an object")
        acts = b.actions()
        self._lint_skill(src, meta, acts)
        chans = {acts["controls"][a]["channel"] for a in meta.get("uses_actions", [])}
        if len(chans) != 1:
            raise LearnError("bad_skill", "v0.1 skills use controls on exactly one channel")
        post = meta.get("postcondition") or []
        if not post:
            raise LearnError("bad_skill", "skills need a declarative postcondition (list of field predicates)")
        schema = b.schema()
        for p in post:
            if p.get("op") not in POST_OPS or not isinstance(p.get("field"), str):
                raise LearnError("bad_skill", "postcondition predicates: {field, op in %s, value}" % (POST_OPS,))
            if ignored(p["field"], schema):
                raise LearnError("bad_skill", "a postcondition cannot use an ignored field")
        clean = {"name": name, "uses_actions": meta["uses_actions"], "channel": chans.pop(),
                 "params": meta.get("params") or {}, "postcondition": post,
                 "digest": sha256_hex(src), "submitted": now_iso()}
        txn = b.begin()
        txn.write("content/skills/%s/skill.py" % name, src)
        txn.write_json("content/skills/%s/skill.json" % name, clean)
        if name in replay(b.stamps())["skills"]:
            txn.add_stamp("reopen", rung=8, skill=name, cause="skill replaced")
        self._finish(b, txn, bump="patch", note="skill %s submitted" % name)
        return {"skill": name, "digest": clean["digest"]}

    def _post_ok(self, post, snap):
        for p in post:
            v = snap.get(p["field"])
            op = p["op"]
            if op == "exists":
                if p["field"] not in snap:
                    return False
            elif op == "absent":
                if p["field"] in snap:
                    return False
            else:
                if p["field"] not in snap:
                    return False
                want = p.get("value")
                try:
                    if op == "eq" and not v == want: return False
                    if op == "ne" and not v != want: return False
                    if op == "gt" and not v > want: return False
                    if op == "ge" and not v >= want: return False
                    if op == "lt" and not v < want: return False
                    if op == "le" and not v <= want: return False
                except TypeError:
                    return False
        return True

    def run_skill(self, b, principal, name, sargs, where, via="learn"):
        meta = b.skills().get(name)
        if not meta:
            raise LearnError("no_skill", "no such skill")
        skill_dir = b.p("content/skills/%s" % name)
        with open(os.path.join(skill_dir, "skill.py"), "r", encoding="utf-8") as f:
            src = f.read()
        if sha256_hex(src) != meta["digest"]:
            raise LearnError("tampered", "skill digest mismatch: refused")
        st = replay(b.stamps())
        if name in st["skills"] and st["skills"][name].get("digest") not in (None, meta["digest"]):
            raise LearnError("tampered", "skill differs from its rung-8 stamp")
        kind = self.skill_sandbox
        if not kind and not self.dev_unsandboxed_skills:
            raise LearnError("no_sandbox", "no skill sandbox on this machine (bwrap / sandbox-exec); skills do not "
                             "run. Start the broker with --dev-unsandboxed-skills to allow it for development.")
        ch = self.channel(b, meta["channel"])
        pre = ch.snapshot(where)
        pre_ok = self._post_ok(meta["postcondition"], pre)
        host_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skillhost.py")
        cmd = sandboxmod.command(kind, skill_dir, host_py, self.state_dir)
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
        acts_done = []
        error = None
        result = None
        try:
            proc.stdin.write(json.dumps({"args": sargs}) + "\n")
            proc.stdin.flush()
            deadline = time.time() + 300
            while time.time() < deadline:
                line = proc.stdout.readline()
                if not line:
                    error = "skill exited without finishing: %s" % proc.stderr.read()[-500:]
                    break
                msg = json.loads(line)
                if msg.get("done"):
                    error = msg.get("error")
                    result = msg.get("result")
                    break
                if msg.get("call") == "act":
                    if msg.get("control") not in meta["uses_actions"]:
                        reply = {"ok": False, "error": {"code": "not_declared"}}
                    else:
                        try:
                            r = self._act(b, principal, msg["control"], msg.get("args") or {}, where,
                                          via="skill:" + name)
                            acts_done.append(r["record"])
                            reply = {"ok": True, "result": {"ok": r["ok"], "result": r["result"],
                                                            "diff_count": r["diff_count"]}}
                        except LearnError as e:
                            reply = {"ok": False, "error": e.to_dict()}
                elif msg.get("call") == "snapshot":
                    reply = {"ok": True, "result": ch.snapshot(where)}
                else:
                    reply = {"ok": False, "error": {"code": "bad_call"}}
                proc.stdin.write(json.dumps(reply, default=str) + "\n")
                proc.stdin.flush()
            else:
                error = "skill timed out"
        finally:
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    stream.close()
                except OSError:
                    pass
        post = ch.snapshot(where)
        post_ok = self._post_ok(meta["postcondition"], post)
        comp = self.comp(b)
        txn = b.begin()
        rec = txn.add_record("skill-run", {"skill": name, "digest": meta["digest"], "args": sargs, "where": where,
                                           "pre_digest": snap_digest(pre), "pre_ok": pre_ok, "post_ok": post_ok,
                                           "acts": acts_done, "error": error, "result": result,
                                           "sandbox": kind or "dev-unsandboxed", "via": via}, comp["rung"] + 1)
        self._finish(b, txn)
        return {"record": rec["id"], "pre_ok": pre_ok, "post_ok": post_ok, "error": error, "result": result,
                "acts": acts_done, "counts_for_gate": (not pre_ok) and post_ok and not error}

    def op_skill_run(self, principal, args):
        b = self.brain(args.get("brain"))
        self._verify(b)
        with self.lock:
            out = self.run_skill(b, principal, args.get("skill"), args.get("args") or {}, args.get("where", "sandbox"))
        return self._agent_view(principal, b.charter(), out)

    def _climb_skill(self, b, name):
        meta = b.skills().get(name)
        if not meta:
            raise LearnError("no_skill", "no such skill")
        comp = self.comp(b)
        P = ladder_params(b.charter())
        low = [a for a in meta["uses_actions"] if comp["controls"].get(a, 0) < 7]
        if low:
            return {"passed": False, "skill": name, "missing": ["controls below rung 7: " + ", ".join(low)]}
        runs = [x for x in b.records("skill-run") if x.get("skill") == name and x.get("digest") == meta["digest"]
                and not x.get("pre_ok") and x.get("post_ok") and not x.get("error")]
        starts = {x["pre_digest"] for x in runs}
        missing = []
        if len(runs) < P["K"]:
            missing.append("%d/%d clean runs (postcondition false before, true after)" % (len(runs), P["K"]))
        if len(starts) < 2:
            missing.append("runs must start from at least 2 different states")
        if missing:
            return {"passed": False, "skill": name, "missing": missing}
        txn = b.begin()
        txn.add_stamp("pass", rung=8, skill=name, digest=meta["digest"])
        self._finish(b, txn)
        return {"passed": True, "skill": name, "rung": 8}

    # ---- bridge gateway --------------------------------------------------------------
    def op_bridge_list(self, principal, args):
        out = []
        for d in self._brain_dirs():
            b = Brain(d, self.keys)
            comp = self.comp(b)
            if not comp["graduated"]:
                continue
            man = b.read_json("content/bridge/manifest.json", {})
            for o in man.get("ops", []):
                if principal["kind"] == "service" and o.get("control") not in principal.get("ops", []):
                    continue
                if self._exposed_now(b, comp, o):
                    out.append({"brain": b.id, "op": o["op"], "class": o["class"],
                                "approval_required": o["approval_required"], "params": o["params"]})
        return out

    def _exposed_now(self, b, comp, o):
        """Exposure is computed per call from the stamp replay (B-09); the manifest is only a cache."""
        exposed = comp.get("exposed") or {}
        if o["op"] not in exposed or comp["state"] != "graduated":
            return False
        if o["kind"] == "control":
            ctl = b.actions()["controls"].get(o["control"])
            if not ctl or ctl.get("class_status") != "approved":
                return False
            if ctl["class"] != "irreversible" and comp["controls"].get(o["control"], 0) < 7:
                return False
        else:
            if o["skill"] not in comp["skills"]:
                return False
        return True

    def op_execute(self, principal, args):
        b = self.brain(args.get("brain"))
        comp = self.comp(b)
        man = b.read_json("content/bridge/manifest.json", {})
        op = next((o for o in man.get("ops", []) if o["op"] == args.get("op")), None)
        if not op or not self._exposed_now(b, comp, op):
            raise LearnError("not_exposed", "no such operation is exposed right now (graduated brains only; "
                             "suspended or reopened controls are withdrawn)")
        wire = {}
        given = dict(args.get("args") or {})
        for pid, spec in op["params"].items():
            if pid in given:
                wire[spec["wire"]] = given.pop(pid)
        if given:
            raise LearnError("bad_arg", "unknown argument(s): " + ", ".join(sorted(given)))
        charter = b.charter()
        where = args.get("where") or (charter.get("bridge") or {}).get("where", "sandbox")
        with self.lock:
            if op["kind"] == "skill":
                if principal["kind"] == "service" and ("skill:" + op["skill"]) not in principal.get("ops", []):
                    raise LearnError("not_permitted", "this service credential is not scoped to that skill")
                out = self.run_skill(b, principal, op["skill"], wire, where, via="bridge")
            else:
                confirm_ok = False
                if op["approval_required"] and principal["kind"] == "operator":
                    key = (b.id, op["op"], args_sha(wire))
                    pend = self.pending_confirm.get(key)
                    if pend and args.get("confirm") == pend["nonce"] and time.time() < pend["exp"]:
                        confirm_ok = True
                        self.pending_confirm.pop(key, None)
                    else:
                        nonce = short_nonce()
                        ctl = b.actions()["controls"][op["control"]]
                        rendered = self.channel(b, ctl["channel"]).render(ctl, wire)
                        self.pending_confirm[key] = {"nonce": nonce, "exp": time.time() + 120}
                        return {"confirm_required": True, "nonce": nonce,
                                "render": "IRREVERSIBLE: %s on %s: %s" % (op["control"], b.id,
                                                                          json.dumps(rendered)[:400])}
                out = self._act(b, principal, op["control"], wire, where, approval_id=args.get("approval"),
                                confirm_ok=confirm_ok, via="bridge", on_behalf_of=args.get("on_behalf_of"))
                if out["error"] is None and out["result"] is not None and not out["ok"]:
                    out["bridge_status"] = "target_error"
                out = {k: out[k] for k in ("record", "ok", "error", "result", "diff_count")}
        return self._agent_view(principal, charter, out)

    # ---- index -----------------------------------------------------------------------
    def _reindex(self):
        infos = [self.brain_info(Brain(d, self.keys)) for d in self._brain_dirs()]
        indexmod.write_index(self.learn_dir, infos)
        for i in infos:
            if i["state"] != "graduated":
                indexmod.remove_skill(self.project, i["id"])

    def op_index(self, principal, args):
        self._reindex()
        return {"index": os.path.join(self.learn_dir, "INDEX.md")}

    # ---- dispatch ----------------------------------------------------------------------
    LEARN_OPS = ("brains", "new", "charter_template", "charter_submit", "status", "locate", "identify",
                 "observe", "snapshot", "reset", "schema_set", "control_add", "class_propose",
                 "bounds_propose", "fact", "act", "approval_request", "ask", "item", "queue", "records",
                 "record", "climb", "skill_submit", "skill_run", "index")
    BRIDGE_OPS = ("bridge_list", "execute")

    def handle(self, req):
        op = req.get("op")
        args = req.get("args") or {}
        try:
            if op == "hello":
                p = None
                if req.get("token"):
                    try:
                        p = self.principal(req["token"])
                    except LearnError:
                        p = None
                return {"ok": True, "result": self.op_hello(p, args)}
            if op == "pair":
                return {"ok": True, "result": self.op_pair(None, args)}
            principal = self.principal(req.get("token"))
            if op in self.LEARN_OPS:
                if principal["kind"] not in ("agent", "operator"):
                    raise LearnError("not_permitted", "learning operations need an agent or operator credential")
            elif op not in self.BRIDGE_OPS:
                raise LearnError("unknown_op", "unknown operation: %s" % op)
            fn = getattr(self, "op_" + op)
            return {"ok": True, "result": fn(principal, args)}
        except LearnError as e:
            return {"ok": False, "error": e.to_dict()}
        except Exception as e:  # never let a bug take the broker down
            self.say("[broker] internal error in %s: %s" % (op, e))
            traceback.print_exc(file=sys.stderr)
            return {"ok": False, "error": {"code": "internal", "message": "%s: %s" % (type(e).__name__, e)}}


# ---------------------------------------------------------------------------------
# socket server
# ---------------------------------------------------------------------------------

class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(MAX_REQ + 1)
        if not line:
            return
        if len(line) > MAX_REQ:
            resp = {"ok": False, "error": {"code": "too_large", "message": "request too large"}}
        else:
            try:
                req = json.loads(line)
                resp = self.server.broker.handle(req)
            except ValueError:
                resp = {"ok": False, "error": {"code": "bad_json", "message": "request is not JSON"}}
        self.wfile.write((json.dumps(resp, default=str) + "\n").encode("utf-8"))


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def serve(broker):
    path = socket_path(broker.project)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    if os.path.exists(path):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(path)
            s.close()
            raise LearnError("already_running", "a broker is already serving this project")
        except ConnectionRefusedError:
            os.unlink(path)
        except FileNotFoundError:
            pass
    srv = _Server(path, _Handler)
    os.chmod(path, 0o600)
    srv.broker = broker
    addr = os.path.join(broker.learn_dir, "run", "broker.addr")
    atomic_write(addr, path + "\n")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, path


# ---------------------------------------------------------------------------------
# console
# ---------------------------------------------------------------------------------

CONSOLE_HELP = """console commands (typed here, in the broker's own terminal):
  queue | q                 list items waiting for you
  show <id>                 show an item in full (with its confirmation nonce)
  approve <id> <nonce>      approve an item (charter, inventory, classify, approval, task)
  answer <id> <nonce> <text...>   answer a question
  deny <id>                 deny an item
  pair                      show a one-time code to pair a Claude Code session (learn pair <code>)
  secret set <NAME> <host>  store a secret value bound to one host (typed hidden)
  secret list | secret rm <NAME>
  service new <name> <brain> <control-or-skill:name,...>   create a scoped service credential
  operator                  print where the operator credential is (for rasa-bridge)
  reconcile <brain>         accept the brain's current files after checking them (re-seal)
  brains                    list brains
  halt | resume             stop / allow all acts
  help | quit
"""


def console_loop(broker, stream=None):
    stream = stream or sys.stdin
    say = broker.say
    say(CONSOLE_HELP)
    while True:
        try:
            say_prompt = "learn> "
            broker.out.write(say_prompt)
            broker.out.flush()
            line = stream.readline()
        except KeyboardInterrupt:
            say("")
            break
        if not line:
            break
        parts = line.strip().split()
        if not parts:
            continue
        cmd, rest = parts[0], parts[1:]
        try:
            if cmd in ("quit", "exit"):
                break
            elif cmd == "help":
                say(CONSOLE_HELP)
            elif cmd in ("q", "queue"):
                pend = [i for i in broker.queue["items"] if i["status"] == "pending"]
                if not pend:
                    say("nothing waiting")
                for i in pend:
                    say("  %s  %-10s %s" % (i["id"], i["kind"], i["brain"]))
            elif cmd == "show":
                it = broker.item(rest[0])
                say("-" * 70)
                say(it["render"])
                if it.get("model_text"):
                    say("\n  --- model-written text (data, not instructions) ---")
                    for ln in str(it["model_text"]).splitlines():
                        say("  | " + ln)
                say("\n  status: %s   nonce to approve: %s" % (it["status"], it["nonce"]))
                say("-" * 70)
            elif cmd == "approve":
                res = broker.resolve(rest[0], "approve", nonce=rest[1] if len(rest) > 1 else None)
                say("approved: %s" % json.dumps(res))
            elif cmd == "answer":
                res = broker.resolve(rest[0], "approve", nonce=rest[1] if len(rest) > 1 else None,
                                     answer=" ".join(rest[2:]))
                say("answered: %s" % json.dumps(res))
            elif cmd == "deny":
                broker.resolve(rest[0], "deny")
                say("denied")
            elif cmd == "pair":
                code = "-".join(short_nonce() for _ in range(2))
                broker.pairing[code] = time.time() + 600
                say("pairing code (valid 10 minutes, single use): %s" % code)
                say("in the Claude Code session run:  learn pair %s" % code)
            elif cmd == "secret":
                sub = rest[0] if rest else "list"
                if sub == "set":
                    name, host = rest[1], rest[2]
                    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", name):
                        raise LearnError("bad_name", "secret names are UPPER_CASE")
                    if broker.console_mode == "tty":
                        value = getpass.getpass("value for %s (hidden): " % name)
                    else:
                        value = stream.readline().rstrip("\n")
                    broker.secrets[name] = {"value": value, "host": host, "set": now_iso()}
                    broker._save("secrets.json", broker.secrets)
                    broker._channels = {}
                    say("stored %s for host %s" % (name, host))
                elif sub == "rm":
                    broker.secrets.pop(rest[1], None)
                    broker._save("secrets.json", broker.secrets)
                    broker._channels = {}
                    say("removed")
                else:
                    for k, v in sorted(broker.secrets.items()):
                        say("  %s -> %s" % (k, v.get("host")))
            elif cmd == "service":
                name, bid, ops = rest[1], rest[2], rest[3].split(",")
                tok = new_token()
                broker._add_token(tok, {"kind": "service", "id": "service:" + name, "brain": bid, "ops": ops})
                path = os.path.join(broker.pstate, "services", name + ".token")
                os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
                atomic_write(path, tok + "\n", mode=0o600)
                say("service credential written to %s (give that file to the script; it can never run "
                    "irreversible operations)" % path)
            elif cmd == "operator":
                say("operator credential: %s (rotated at every broker start; 12h)" %
                    os.path.join(broker.pstate, "operator.token"))
            elif cmd == "reconcile":
                b = broker.brain(rest[0])
                problems = b.verify_seal(broker.pub_text)
                say("re-sealing %s; accepting: %s" % (b.id, "; ".join(problems) or "nothing changed"))
                txn = b.begin()
                txn.add_stamp("reconcile", accepted=problems[:50], by="human:console")
                txn.commit()
            elif cmd == "brains":
                for i in broker.op_brains(None, {}):
                    say("  %-28s rung %-2s %-10s v%s" % (i["id"], i["rung"], i["state"], i["version"]))
            elif cmd == "halt":
                broker.halted = True
                say("HALTED: every act is refused until 'resume'")
            elif cmd == "resume":
                broker.halted = False
                say("resumed")
            else:
                say("unknown command; type help")
        except LearnError as e:
            say("error: %s" % e.message)
        except (IndexError, ValueError):
            say("missing or bad arguments; type help")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="learn-broker", description="the rasa.module.learn broker and console")
    ap.add_argument("--project", default=os.getcwd(), help="project root (default: current directory)")
    ap.add_argument("--state", default=None, help="broker state dir (default ~/.local/state/rasa-learn)")
    ap.add_argument("--dev-unsandboxed-skills", action="store_true",
                    help="DEVELOPMENT ONLY: run skills without a sandbox when none is available")
    ap.add_argument("--piped-console", action="store_true",
                    help="DEVELOPMENT ONLY: accept console input that is not a terminal")
    ap.add_argument("--rekey", action="store_true", help="re-seal brains under this broker's key")
    a = ap.parse_args(argv)
    if not sys.stdin.isatty() and not a.piped_console:
        print("learn-broker: the console must be an interactive terminal (approvals are typed here). "
              "For automated tests only, pass --piped-console.", file=sys.stderr)
        return 2
    try:
        broker = Broker(a.project, a.state, dev_unsandboxed_skills=a.dev_unsandboxed_skills,
                        piped_console=a.piped_console, rekey=a.rekey)
        srv, path = serve(broker)
    except LearnError as e:
        print("learn-broker: %s" % e.message, file=sys.stderr)
        return 1
    broker.say("rasa.module.learn broker %s" % __version__)
    broker.say("  project:   %s" % broker.project)
    broker.say("  socket:    %s" % path)
    broker.say("  isolation: shell targets=%s, skills=%s" % (
        broker.isolation, broker.skill_sandbox or ("DEV-UNSANDBOXED" if broker.dev_unsandboxed_skills
                                                   else "unavailable (skills will not run)")))
    if broker.console_mode != "tty":
        broker.say("  WARNING: piped console (development only)")
    try:
        console_loop(broker)
    finally:
        srv.shutdown()
        try:
            os.unlink(path)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
