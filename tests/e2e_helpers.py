"""Shared helpers for the end-to-end tests: a throwaway project with the learner
installed, and a Broker driven in-process (console decisions via `resolve`)."""

import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIB = os.path.join(ROOT, "content", "lib")
if LIB not in sys.path:
    sys.path.insert(0, LIB)

from rasalearn.broker import Broker  # noqa: E402
from rasalearn.util import LearnError  # noqa: E402


def make_project():
    tmp = tempfile.mkdtemp(prefix="learn-test-")
    project = os.path.join(tmp, "project")
    learn = os.path.join(project, ".claude", "learn")
    os.makedirs(learn)
    shutil.copytree(os.path.join(ROOT, "content", "templates"), os.path.join(learn, "templates"))
    with open(os.path.join(learn, "config.json"), "w") as f:
        json.dump({"publisher": "rasa"}, f)
    state = os.path.join(tmp, "state")
    return tmp, project, state


class Driver:
    """Calls the broker the way the socket would, and plays the human at the console."""

    def __init__(self, project, state, **kw):
        self.out = io.StringIO()
        self.broker = Broker(project, state, out=self.out, piped_console=True, **kw)
        code = "pair-code"
        self.broker.pairing[code] = 10 ** 12
        res = self.broker.handle({"op": "pair", "args": {"code": code}})
        self.token = res["result"]["token"]

    def op(self, op, **args):
        res = self.broker.handle({"op": op, "args": args, "token": self.token})
        if not res["ok"]:
            raise LearnError(res["error"]["code"], res["error"]["message"])
        return res["result"]

    def op_raw(self, _op, token=None, **args):
        return self.broker.handle({"op": _op, "args": args, "token": token or self.token})

    def approve(self, iid, answer=None):
        it = self.broker.item(iid)
        return self.broker.resolve(iid, "approve", nonce=it["nonce"], answer=answer)
