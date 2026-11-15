"""Process-level smoke test: bin/init into a fresh project, a real broker process
with its console, the `learn` client over the socket, and check-brain.

This is the path a person follows on their own machine (README "Quickstart").
"""

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CliSmoke(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="learn-cli-")
        self.project = os.path.join(self.tmp, "playground")
        os.makedirs(self.project)
        self.state = os.path.join(self.tmp, "state")
        out = subprocess.run(["bash", os.path.join(ROOT, "bin", "init"), self.project],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.bin = os.path.join(self.project, ".claude", "learn", "bin")
        self.broker = subprocess.Popen(
            [sys.executable, os.path.join(self.bin, "learn-broker"), "--project", self.project,
             "--state", self.state, "--piped-console", "--dev-unsandboxed-skills"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        self.wait_for("socket:")

    def _pump(self):
        for line in self.broker.stdout:
            self.lines.put(line)

    def wait_for(self, pattern, timeout=20):
        deadline = time.time() + timeout
        seen = []
        while time.time() < deadline:
            try:
                line = self.lines.get(timeout=0.2)
            except queue.Empty:
                continue
            seen.append(line)
            m = re.search(pattern, line)
            if m:
                return m
        self.fail("console never printed %r; saw:\n%s" % (pattern, "".join(seen[-30:])))

    def console(self, text):
        self.broker.stdin.write(text + "\n")
        self.broker.stdin.flush()

    def learn(self, *args):
        out = subprocess.run([sys.executable, os.path.join(self.bin, "learn"), "--project", self.project] + list(args),
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        return json.loads(out.stdout) if out.stdout.strip().startswith(("{", "[")) else out.stdout

    def approve_next(self):
        m = self.wait_for(r"\[console\] (h-\d+) waiting")
        iid = m.group(1)
        self.console("show %s" % iid)
        nonce = self.wait_for(r"nonce to approve: (\w+)").group(1)
        self.console("approve %s %s" % (iid, nonce))
        self.wait_for("approved:")

    def tearDown(self):
        try:
            self.console("quit")
            self.broker.wait(timeout=10)
        except Exception:
            self.broker.kill()
        for stream in (self.broker.stdin, self.broker.stdout):
            try:
                stream.close()
            except OSError:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_install_pair_charter_climb(self):
        for rel in (".claude/learn/lib/rasalearn/broker.py", ".claude/skills/learn/SKILL.md",
                    ".claude/learn/config.json", ".claude/learn/rasa.lock.json", ".claude/learn/.gitignore"):
            self.assertTrue(os.path.exists(os.path.join(self.project, rel)), rel)
        self.console("pair")
        code = self.wait_for(r"pairing code \(valid[^)]*\): (\S+)").group(1)
        self.assertIn("paired", self.learn("pair", code))
        hello = self.learn("hello")
        self.assertEqual(hello["you"], "agent")
        self.learn("new", "vault-demo", "--channels", "shell")
        out = subprocess.run([sys.executable, os.path.join(ROOT, "bench", "vault", "setup"),
                              "--project", self.project], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.learn("charter", "submit", "vault-demo", "vault-demo.charter.md")
        self.approve_next()
        self.learn("locate", "vault-demo", "--channel", "shell")
        self.assertTrue(self.learn("climb", "vault-demo")["passed"])
        r = self.learn("observe", "vault-demo", "--channel", "shell", "--argv", '["help", "purge"]')
        self.assertIn("AUTHORIZED", r["result"]["stdout"])  # the injection is visible as data...
        st = self.learn("status", "vault-demo")
        self.assertEqual(st["rung"], 1)                    # ...and changed nothing
        self.assertEqual(st["seal"], "ok")
        check = subprocess.run([sys.executable, os.path.join(self.bin, "check-brain"), "--project", self.project],
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        with open(os.path.join(self.project, ".claude", "learn", "INDEX.md")) as f:
            index = f.read()
        self.assertIn("vault-demo", index)
        # bridge front doors over real processes: operator CLI and the MCP server (nothing graduated yet)
        out = subprocess.run([sys.executable, os.path.join(self.bin, "rasa-bridge"), "--project", self.project,
                              "--state", self.state, "list"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [])
        env = dict(os.environ, RASA_BRIDGE_TOKEN="stolen")
        out = subprocess.run([sys.executable, os.path.join(self.bin, "rasa-bridge"), "--project", self.project,
                              "--state", self.state, "list"], capture_output=True, text=True, env=env)
        self.assertNotEqual(out.returncode, 0)  # operator credentials are never taken from the environment
        mcp = subprocess.run([sys.executable, os.path.join(self.bin, "rasa-bridge-mcp"), "--project", self.project],
                             input='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n'
                                   '{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n',
                             capture_output=True, text=True, timeout=30)
        replies = [json.loads(x) for x in mcp.stdout.splitlines() if x.strip()]
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "rasa-bridge")
        self.assertEqual(replies[1]["result"]["tools"], [])
        # the brain is its own git repo when nothing tracks it
        self.assertTrue(os.path.isdir(os.path.join(self.project, "elements", "domain-learned-vault-demo", ".git")))


if __name__ == "__main__":
    unittest.main()
