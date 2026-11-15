"""Runs one skill inside the sandbox. Standalone: imports nothing from rasalearn.

Protocol (JSON lines):
  broker -> host (stdin, first line): {"args": {...}}
  host -> broker (stdout):  {"call": "act", "control": "...", "args": {...}}
                            {"call": "snapshot"}
                            {"done": true, "result": ...} | {"error": "..."}
  broker -> host (stdin):   {"ok": true, "result": {...}} | {"ok": false, "error": {...}}

A skill file defines `run(ctx, **args)`. `ctx.act(control_id, **args)` and
`ctx.snapshot()` are the only ways it can affect or see the world.
"""

import json
import sys
import types


class SkillError(Exception):
    pass


class Ctx:
    def __init__(self, rin, rout):
        self._in = rin
        self._out = rout

    def _call(self, msg):
        self._out.write(json.dumps(msg) + "\n")
        self._out.flush()
        line = self._in.readline()
        if not line:
            raise SkillError("broker closed the channel")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise SkillError(json.dumps(reply.get("error")))
        return reply.get("result")

    def act(self, control_id, **args):
        return self._call({"call": "act", "control": control_id, "args": args})

    def snapshot(self):
        return self._call({"call": "snapshot"})


def main():
    path = sys.argv[1]
    rin, rout = sys.stdin, sys.stdout
    sys.stdout = sys.stderr  # stray prints must not corrupt the protocol
    first = json.loads(rin.readline() or "{}")
    args = first.get("args", {})
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    mod = types.ModuleType("skill")
    try:
        exec(compile(src, "skill.py", "exec"), mod.__dict__)
        result = mod.run(Ctx(rin, rout), **args)
        rout.write(json.dumps({"done": True, "result": result}, default=str) + "\n")
    except Exception as e:  # report, never crash silently
        rout.write(json.dumps({"done": True, "error": "%s: %s" % (type(e).__name__, e)}) + "\n")
    rout.flush()


if __name__ == "__main__":
    main()
