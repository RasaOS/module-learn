"""`learn` — the model-facing client. Every command is a *request* to the broker.

The client holds only an agent credential (from `learn pair <code>`). It cannot
approve, sign or write brain state; the broker does all of that, and asks the
human at its console when a gate needs a person.
"""

import argparse
import json
import os
import socket
import sys

from .util import LearnError


def find_project(start=None):
    cur = os.path.realpath(start or os.getcwd())
    while True:
        if os.path.isdir(os.path.join(cur, ".claude", "learn")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            raise LearnError("no_project", "no .claude/learn found here or above; run module-learn's bin/init")
        cur = parent


def broker_socket(project):
    addr = os.path.join(project, ".claude", "learn", "run", "broker.addr")
    if os.path.exists(addr):
        with open(addr) as f:
            return f.read().strip()
    return os.path.join(project, ".claude", "learn", "run", "broker.sock")


def call(project, op, args=None, token=None, timeout=600):
    path = broker_socket(project)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
    except (FileNotFoundError, ConnectionRefusedError):
        raise LearnError("no_broker", "the broker is not running. Ask the human to start it in their own "
                         "terminal: .claude/learn/bin/learn-broker")
    try:
        s.sendall((json.dumps({"op": op, "args": args or {}, "token": token}) + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    finally:
        s.close()
    resp = json.loads(buf.decode("utf-8"))
    if not resp.get("ok"):
        err = resp.get("error") or {}
        raise LearnError(err.get("code", "error"), err.get("message", "error"),
                         **{k: v for k, v in err.items() if k not in ("code", "message")})
    return resp["result"]


def agent_token_path(project):
    return os.path.join(project, ".claude", "learn", "run", "agent.token")


def read_agent_token(project):
    try:
        with open(agent_token_path(project)) as f:
            return f.read().strip()
    except FileNotFoundError:
        return None


def _json_arg(text, what):
    if text is None:
        return None
    if text.startswith("@"):
        with open(text[1:], "r", encoding="utf-8") as f:
            text = f.read()
    try:
        return json.loads(text)
    except ValueError as e:
        raise LearnError("bad_json", "%s is not valid JSON: %s" % (what, e))


def build_parser():
    ap = argparse.ArgumentParser(prog="learn", description="the rasa.module.learn client (requests to the broker)")
    ap.add_argument("--project", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, help_):
        return sub.add_parser(name, help=help_)

    add("hello", "check the broker is up")
    p = add("pair", "pair this session with the broker using the code shown at its console")
    p.add_argument("code")
    add("brains", "list brains")
    add("queue", "list items waiting for the human")
    p = add("item", "status of a queued item")
    p.add_argument("item")
    p = add("new", "create a brain")
    p.add_argument("brain")
    p.add_argument("--channels", required=True, help="comma list: shell,http")
    p.add_argument("--type", default="instance", choices=["instance", "class", "composite"])
    p = add("charter", "charter template | submit")
    p.add_argument("action", choices=["template", "submit"])
    p.add_argument("brain")
    p.add_argument("draft", nargs="?")
    p = add("status", "ladder position and what the next gate needs")
    p.add_argument("brain")
    for name, help_ in (("locate", "rung 1: is the target reachable"), ("identify", "rung 2: fingerprint it"),
                        ("reset", "restore the sandbox")):
        p = add(name, help_)
        p.add_argument("brain")
        p.add_argument("--channel", required=True)
    p = add("observe", "passive probe (charter-listed only)")
    p.add_argument("brain")
    p.add_argument("--channel", required=True)
    p.add_argument("--argv", help="shell: JSON list, e.g. '[\"--help\"]'")
    p.add_argument("--path", help="http: a charter-listed path")
    p.add_argument("--no-auth", action="store_true")
    p.add_argument("--doc", action="store_true", help="mark this probe as reading documentation")
    p = add("snapshot", "capture state")
    p.add_argument("brain")
    p.add_argument("--channel", required=True)
    p.add_argument("--where", default="sandbox")
    p.add_argument("--show", action="store_true")
    p = add("schema", "declare a volatile field (needs idle-pair evidence)")
    p.add_argument("brain")
    p.add_argument("--match", required=True)
    p.add_argument("--cmp", required=True, choices=["ignore", "numeric"])
    p.add_argument("--tol", type=float)
    p.add_argument("--evidence", required=True, help="snapshot ids in pairs: a1,b1,a2,b2")
    p = add("control", "add or update a control definition")
    p.add_argument("brain")
    p.add_argument("--json", required=True, help="JSON or @file")
    p = add("class", "propose a risk class")
    p.add_argument("brain")
    p.add_argument("control")
    p.add_argument("cls", choices=["observe", "reversible-candidate", "bounded", "irreversible"])
    p.add_argument("--undo")
    p.add_argument("--category")
    p.add_argument("--bounds", help="JSON list of typed bounds")
    p = add("bounds", "set typed bounds on a control")
    p.add_argument("brain")
    p.add_argument("control")
    p.add_argument("--json", required=True)
    p = add("fact", "propose a structured fact")
    p.add_argument("brain")
    p.add_argument("--json", required=True)
    p = add("act", "run a control through the guard")
    p.add_argument("brain")
    p.add_argument("control")
    p.add_argument("--args", default="{}")
    p.add_argument("--where", default="sandbox")
    p.add_argument("--predict", help='JSON, e.g. {"expect":[{"field":"...","delta":1}],"exclusive":true} '
                                     'or {"no_change":true}')
    p.add_argument("--undo-of", help="the forward act-result id this act undoes")
    p.add_argument("--approval", help="approval id from the console")
    p = add("approval", "ask the human for a one-time approval of an irreversible act")
    p.add_argument("brain")
    p.add_argument("control")
    p.add_argument("--args", default="{}")
    p.add_argument("--where", default="sandbox")
    p.add_argument("--reason", required=True)
    p = add("ask", "ask the human a question at the console")
    p.add_argument("brain")
    p.add_argument("question")
    p.add_argument("--choices")
    p = add("climb", "attempt the next gate")
    p.add_argument("brain")
    p.add_argument("--control")
    p.add_argument("--skill")
    p = add("skill", "submit | run a skill")
    p.add_argument("action", choices=["submit", "run"])
    p.add_argument("brain")
    p.add_argument("name", help="submit: draft folder under .claude/learn/drafts/; run: skill name")
    p.add_argument("--args", default="{}")
    p.add_argument("--where", default="sandbox")
    p = add("records", "recent records")
    p.add_argument("brain")
    p.add_argument("--kind")
    p.add_argument("--last", type=int, default=20)
    p = add("record", "one record in full")
    p.add_argument("brain")
    p.add_argument("record")
    add("index", "regenerate .claude/learn/INDEX.md")
    return ap


def run(argv=None):
    a = build_parser().parse_args(argv)
    project = find_project(a.project)
    tok = read_agent_token(project)
    cmd = a.cmd
    if cmd == "pair":
        res = call(project, "pair", {"code": a.code, "client": "claude-code"})
        path = agent_token_path(project)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(res["token"] + "\n")
        return {"paired": res["id"], "expires_in_s": res["expires_in_s"]}
    if cmd == "hello":
        return call(project, "hello", {}, tok)
    simple = {"brains": "brains", "queue": "queue", "index": "index"}
    if cmd in simple:
        return call(project, simple[cmd], {}, tok)
    if cmd == "item":
        return call(project, "item", {"item": a.item}, tok)
    if cmd == "new":
        return call(project, "new", {"brain": a.brain, "type": a.type,
                                     "channels": [c.strip() for c in a.channels.split(",") if c.strip()]}, tok)
    if cmd == "charter":
        if a.action == "template":
            return call(project, "charter_template", {"brain": a.brain}, tok)
        return call(project, "charter_submit", {"brain": a.brain, "draft": a.draft}, tok)
    if cmd == "status":
        return call(project, "status", {"brain": a.brain}, tok)
    if cmd in ("locate", "identify", "reset"):
        return call(project, cmd, {"brain": a.brain, "channel": a.channel}, tok)
    if cmd == "observe":
        probe = {}
        if a.argv:
            probe["argv"] = _json_arg(a.argv, "--argv")
        if a.path:
            probe["path"] = a.path
            probe["auth"] = not a.no_auth
        return call(project, "observe", {"brain": a.brain, "channel": a.channel, "probe": probe, "doc": a.doc}, tok)
    if cmd == "snapshot":
        return call(project, "snapshot", {"brain": a.brain, "channel": a.channel, "where": a.where,
                                          "show": a.show}, tok)
    if cmd == "schema":
        return call(project, "schema_set", {"brain": a.brain, "match": a.match, "cmp": a.cmp, "tol": a.tol,
                                            "evidence": [x.strip() for x in a.evidence.split(",") if x.strip()]}, tok)
    if cmd == "control":
        return call(project, "control_add", {"brain": a.brain, "control": _json_arg(a.json, "--json")}, tok)
    if cmd == "class":
        return call(project, "class_propose", {"brain": a.brain, "control": a.control, "class": a.cls,
                                               "undo": a.undo, "category": a.category,
                                               "bounds": _json_arg(a.bounds, "--bounds")}, tok)
    if cmd == "bounds":
        return call(project, "bounds_propose", {"brain": a.brain, "control": a.control,
                                                "bounds": _json_arg(a.json, "--json")}, tok)
    if cmd == "fact":
        return call(project, "fact", {"brain": a.brain, "fact": _json_arg(a.json, "--json")}, tok)
    if cmd == "act":
        return call(project, "act", {"brain": a.brain, "control": a.control, "args": _json_arg(a.args, "--args"),
                                     "where": a.where, "predict": _json_arg(a.predict, "--predict"),
                                     "undo_of": a.undo_of, "approval": a.approval}, tok)
    if cmd == "approval":
        return call(project, "approval_request", {"brain": a.brain, "control": a.control,
                                                  "args": _json_arg(a.args, "--args"), "where": a.where,
                                                  "reason": a.reason}, tok)
    if cmd == "ask":
        return call(project, "ask", {"brain": a.brain, "question": a.question,
                                     "choices": a.choices.split(",") if a.choices else []}, tok)
    if cmd == "climb":
        return call(project, "climb", {"brain": a.brain, "control": a.control, "skill": a.skill}, tok)
    if cmd == "skill":
        if a.action == "submit":
            return call(project, "skill_submit", {"brain": a.brain, "draft": a.name}, tok)
        return call(project, "skill_run", {"brain": a.brain, "skill": a.name, "args": _json_arg(a.args, "--args"),
                                           "where": a.where}, tok)
    if cmd == "records":
        return call(project, "records", {"brain": a.brain, "kind": a.kind, "last": a.last}, tok)
    if cmd == "record":
        return call(project, "record", {"brain": a.brain, "record": a.record}, tok)
    raise LearnError("bad_cmd", "unknown command")


def main(argv=None):
    try:
        res = run(argv)
    except LearnError as e:
        print(json.dumps({"error": e.to_dict()}, indent=2), file=sys.stderr)
        return 1
    if isinstance(res, str):
        print(res)
    else:
        print(json.dumps(res, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
