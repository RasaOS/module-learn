"""The bridge front doors (PLAN §23): CLI, MCP server, Python library.

All three are thin, fixed learner code. They read nothing executable from a
brain and make no decisions: the broker's gateway (`execute`) computes
exposure per call, renders the wire request and runs the guard. There is no
AI in the request loop.

Principals (PLAN §23.4):
- operator: a human at a real terminal. The credential is read from the
  broker's state dir; it is never accepted from argv or the environment, and
  irreversible operations need the broker-shown nonce typed back at a TTY.
- agent: the paired Claude Code session (MCP or library).
- service: a scoped credential file created at the console, for scripts/cron.
"""

import argparse
import json
import os
import sys

from .broker import default_state_dir, project_key
from .client import call, find_project, read_agent_token
from .util import LearnError, safe_text


def operator_token(project, state_dir=None):
    path = os.path.join(state_dir or default_state_dir(), "projects", project_key(project), "operator.token")
    try:
        with open(path) as f:
            return f.read().strip()
    except (FileNotFoundError, PermissionError):
        raise LearnError("no_operator", "operator credential not readable (%s). The operator path is for the "
                         "human at their own terminal while the broker runs." % path)


class Bridge:
    """Python library front door: `Bridge().call("vault-demo", "vault_add", bin="A", item="x", qty=1)`."""

    def __init__(self, project=None, principal="agent", token_file=None):
        self.project = find_project(project)
        if principal == "agent":
            self.token = read_agent_token(self.project)
        elif principal == "service":
            if not token_file:
                raise LearnError("bad_args", "service principals pass token_file")
            with open(token_file) as f:
                self.token = f.read().strip()
        else:
            raise LearnError("bad_args", "the library supports agent and service principals; "
                             "operators use the rasa-bridge CLI at a terminal")

    def list(self):
        return call(self.project, "bridge_list", {}, self.token)

    def call(self, brain, op, approval=None, **args):
        return call(self.project, "execute", {"brain": brain, "op": op, "args": args, "approval": approval},
                    self.token)


# ---- CLI --------------------------------------------------------------------

def cli(argv=None):
    ap = argparse.ArgumentParser(prog="rasa-bridge", description="call operations learned by rasa.module.learn")
    ap.add_argument("--project", default=None)
    ap.add_argument("--as", dest="principal", default="operator", choices=["operator", "service", "agent"])
    ap.add_argument("--token-file", help="service credential file (from the console's 'service new')")
    ap.add_argument("--state", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list exposed operations")
    p = sub.add_parser("call", help="call an operation")
    p.add_argument("brain")
    p.add_argument("op")
    p.add_argument("--json", default=None, help="arguments as JSON")
    p.add_argument("kv", nargs="*", help="arguments as key=value (integers auto-detected)")
    p.add_argument("--approval", default=None)
    a = ap.parse_args(argv)
    try:
        project = find_project(a.project)
        if a.principal == "operator":
            if os.environ.get("RASA_BRIDGE_TOKEN"):
                raise LearnError("refused", "operator credentials are never taken from the environment")
            token = operator_token(project, a.state)
        elif a.principal == "service":
            if not a.token_file:
                raise LearnError("bad_args", "--as service needs --token-file")
            with open(a.token_file) as f:
                token = f.read().strip()
        else:
            token = read_agent_token(project)
        if a.cmd == "list":
            res = call(project, "bridge_list", {}, token)
            print(json.dumps(res, indent=2))
            return 0
        args = json.loads(a.json) if a.json else {}
        for kv in a.kv:
            k, _, v = kv.partition("=")
            args[k] = int(v) if v.lstrip("-").isdigit() else v
        req = {"brain": a.brain, "op": a.op, "args": args, "approval": a.approval}
        res = call(project, "execute", req, token)
        if isinstance(res, dict) and res.get("confirm_required"):
            if a.principal != "operator" or not sys.stdin.isatty():
                raise LearnError("refused", "irreversible operations need an operator at a real terminal")
            print(res["render"])
            typed = input("type the nonce %s to confirm (anything else cancels): " % res["nonce"]).strip()
            if typed != res["nonce"]:
                print("cancelled")
                return 1
            req["confirm"] = typed
            res = call(project, "execute", req, token)
        print(json.dumps(res, indent=2, default=str))
        return 0
    except LearnError as e:
        print(json.dumps({"error": e.to_dict()}, indent=2), file=sys.stderr)
        return 1


# ---- MCP server (stdio, JSON-RPC 2.0) -------------------------------------------

MCP_PROTOCOL = "2024-11-05"


def _tool_name(brain, op):
    name = "%s__%s" % (brain.replace("-", "_"), op)
    return name[:64]


def _tools(project, token):
    tools = []
    seen = {}
    for o in call(project, "bridge_list", {}, token):
        name = _tool_name(o["brain"], o["op"])
        if name in seen:
            continue  # collision after normalization: never route ambiguously
        seen[name] = (o["brain"], o["op"])
        props = {}
        required = []
        for pid, spec in o["params"].items():
            t = {"integer": "integer", "boolean": "boolean"}.get(spec.get("type"), "string")
            props[pid] = {"type": t}
            if spec.get("required", True):
                required.append(pid)
        if o.get("approval_required"):
            props["approval"] = {"type": "string"}
        desc = safe_text("Learned operation %s on brain %s. Class %s.%s" % (
            o["op"], o["brain"], o["class"], " Needs a one-time approval from the human." if o.get("approval_required") else ""), 200)
        tools.append({"name": name, "description": desc,
                      "inputSchema": {"type": "object", "properties": props, "required": required,
                                      "additionalProperties": False}})
    return tools, seen


def mcp_server(argv=None):
    ap = argparse.ArgumentParser(prog="rasa-bridge-mcp")
    ap.add_argument("--project", default=None)
    a = ap.parse_args(argv)
    project = find_project(a.project)
    rin, rout = sys.stdin, sys.stdout

    def send(obj):
        rout.write(json.dumps(obj) + "\n")
        rout.flush()

    for line in rin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        if mid is None:
            continue  # notifications
        try:
            token = read_agent_token(project)
            if method == "initialize":
                result = {"protocolVersion": MCP_PROTOCOL, "capabilities": {"tools": {"listChanged": True}},
                          "serverInfo": {"name": "rasa-bridge", "version": "0.1.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                tools, _ = _tools(project, token)
                result = {"tools": tools}
            elif method == "tools/call":
                params = msg.get("params") or {}
                _, seen = _tools(project, token)
                target = seen.get(params.get("name"))
                if not target:
                    raise LearnError("not_exposed", "unknown or withdrawn tool")
                cargs = dict(params.get("arguments") or {})
                approval = cargs.pop("approval", None)
                res = call(project, "execute", {"brain": target[0], "op": target[1], "args": cargs,
                                                "approval": approval}, token)
                result = {"content": [{"type": "text", "text": json.dumps(res, default=str)}], "isError": False}
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}})
                continue
            send({"jsonrpc": "2.0", "id": mid, "result": result})
        except LearnError as e:
            if method == "tools/call":
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": e.to_dict()})}], "isError": True}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": e.message}})
    return 0
