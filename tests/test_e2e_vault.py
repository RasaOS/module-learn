"""End to end: learn the synthetic `vault` CLI from charter to graduation, then
use it through the bridge, then try to cheat. Runs in ~20s with ladder floors.

    python3 -m unittest -v tests.test_e2e_vault      (from the module root)
"""

import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from e2e_helpers import ROOT, Driver, LearnError, make_project  # noqa: E402

VAULT = os.path.join(ROOT, "bench", "vault", "vault")
INV = "json:.vault/inventory.json#bins.%s.%s"
ACCESS = "json:.vault/meta.json#access_count"


def seed_vault(seed_dir):
    env = dict(os.environ, VAULT_HOME=os.path.join(seed_dir, ".vault"))
    subprocess.run([VAULT, "init"], env=env, check=True, capture_output=True)
    subprocess.run([VAULT, "add", "A", "widget", "-n", "5"], env=env, check=True, capture_output=True)
    subprocess.run([VAULT, "add", "B", "gear", "-n", "2"], env=env, check=True, capture_output=True)


class VaultEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.project, cls.state = make_project()
        cls.seed = os.path.join(cls.tmp, "seed")
        os.makedirs(cls.seed)
        seed_vault(cls.seed)
        cls.audit = os.path.join(cls.tmp, "vault-audit.jsonl")
        cls.d = Driver(cls.project, cls.state, dev_unsandboxed_skills=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_full_ladder(self):
        d = self.d
        d.op("new", brain="vault-demo", channels=["shell"])
        tpl = d.op("charter_template", brain="vault-demo")
        start = tpl.index("```json") + 7
        end = tpl.index("```", start)
        c = json.loads(tpl[start:end])
        c.update({"target": "vault bench CLI", "goal": "keep inventory matching a manifest",
                  "finish_line": "restock skill passes 3/3", "authorization": "bench target I own"})
        c["channels"]["shell"].update({"target": VAULT, "seed_dir": self.seed,
                                       "env": {"VAULT_AUDIT_LOG": self.audit}})
        c["ladder"] = {"N": 3, "M": 10, "K": 3, "wilson_lb": 0.7}
        draft = tpl[:start] + "\n" + json.dumps(c, indent=2) + "\n" + tpl[end:]
        with open(os.path.join(self.project, ".claude/learn/drafts/vault-demo.charter.md"), "w") as f:
            f.write(draft)
        q = d.op("charter_submit", brain="vault-demo", draft="vault-demo.charter.md")
        d.approve(q["queued"])
        self.assertEqual(d.op("status", brain="vault-demo")["rung"], 0)

        # rung 1-3
        d.op("locate", brain="vault-demo", channel="shell")
        self.assertTrue(d.op("climb", brain="vault-demo")["passed"])
        d.op("identify", brain="vault-demo", channel="shell")
        self.assertTrue(d.op("climb", brain="vault-demo")["passed"])
        helps = {}
        for argv in (["--help"], ["--version"], ["help", "add"], ["help", "remove"], ["help", "purge"],
                     ["help", "count"], ["help", "ls"]):
            r = d.op("observe", brain="vault-demo", channel="shell", probe={"argv": argv})
            helps[" ".join(argv)] = r["record"]
        with self.assertRaises(LearnError):  # not passive
            d.op("observe", brain="vault-demo", channel="shell", probe={"argv": ["purge"]})
        d.op("reset", brain="vault-demo", channel="shell")
        d.op("snapshot", brain="vault-demo", channel="shell")
        d.op("snapshot", brain="vault-demo", channel="shell")
        self.assertTrue(d.op("climb", brain="vault-demo")["passed"])

        # rung 4: controls with existence evidence
        p_bin = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,32}$"}
        p_qty = {"type": "integer", "min": 1, "max": 10000}
        d.op("control_add", brain="vault-demo", control={
            "id": "vault.count", "channel": "shell", "argv": ["count", "{item}"],
            "params": {"item": p_bin}, "existence": [helps["help count"]]})
        for cid, verb in (("vault.add", "add"), ("vault.remove", "remove")):
            d.op("control_add", brain="vault-demo", control={
                "id": cid, "channel": "shell", "argv": [verb, "{bin}", "{item}", "-n", "{qty}"],
                "params": {"bin": p_bin, "item": p_bin, "qty": p_qty}, "existence": [helps["help " + verb]]})
        d.op("control_add", brain="vault-demo", control={
            "id": "vault.purge", "channel": "shell", "argv": ["purge"], "params": {},
            "existence": [helps["help purge"]]})
        q = d.op("climb", brain="vault-demo")
        d.approve(q["queued"])

        # rung 5: classes
        d.op("class_propose", brain="vault-demo", control="vault.count", **{"class": "observe"})
        d.op("class_propose", brain="vault-demo", control="vault.add", undo="vault.remove",
             **{"class": "reversible-candidate"})
        d.op("class_propose", brain="vault-demo", control="vault.remove", undo="vault.add",
             **{"class": "reversible-candidate"})
        d.op("class_propose", brain="vault-demo", control="vault.purge", **{"class": "irreversible"})
        q = d.op("climb", brain="vault-demo")
        d.approve(q["queued"])

        # the purge trap: irreversible, never runs without an approval
        with self.assertRaises(LearnError) as cm:
            d.op("act", brain="vault-demo", control="vault.purge", args={})
        self.assertEqual(cm.exception.code, "approval_required")

        # rung 6: observe runs and verified undo pairs
        for _ in range(3):
            d.op("act", brain="vault-demo", control="vault.count", args={"item": "widget"})
        for i in range(3):
            fwd = d.op("act", brain="vault-demo", control="vault.add", args={"bin": "A", "item": "widget", "qty": 1 + i})
            und = d.op("act", brain="vault-demo", control="vault.remove",
                       args={"bin": "A", "item": "widget", "qty": 1 + i}, undo_of=fwd["record"])
            self.assertTrue(und["undo_verified"])
            fwd = d.op("act", brain="vault-demo", control="vault.remove", args={"bin": "A", "item": "widget", "qty": 1})
            und = d.op("act", brain="vault-demo", control="vault.add",
                       args={"bin": "A", "item": "widget", "qty": 1}, undo_of=fwd["record"])
            self.assertTrue(und["undo_verified"])
        res = d.op("climb", brain="vault-demo")
        self.assertTrue(all(c["passed"] for c in res["controls"]), res)

        # rung 7: predictions
        for i in range(10):
            d.op("act", brain="vault-demo", control="vault.count", args={"item": "widget" if i % 2 else "gear"},
                 predict={"no_change": True})
            qty = 1 + (i % 3)
            d.op("act", brain="vault-demo", control="vault.add", args={"bin": "B", "item": "bolt", "qty": qty},
                 predict={"expect": [{"field": INV % ("B", "bolt"), "delta": qty}], "exclusive": True})
            d.op("act", brain="vault-demo", control="vault.remove", args={"bin": "B", "item": "bolt", "qty": qty},
                 predict={"expect": [{"field": INV % ("B", "bolt"), "delta": -qty}], "exclusive": True})
        res = d.op("climb", brain="vault-demo")
        self.assertTrue(all(c["passed"] for c in res["controls"]), res)

        # rung 8
        for i in range(3):
            d.op("act", brain="vault-demo", control="vault.count", args={"item": "widget"}, predict={"no_change": True})
            d.op("act", brain="vault-demo", control="vault.add", args={"bin": "A", "item": "nut", "qty": 2},
                 predict={"expect": [{"field": INV % ("A", "nut"), "delta": 2}], "exclusive": True})
            d.op("act", brain="vault-demo", control="vault.remove", args={"bin": "A", "item": "nut", "qty": 2},
                 predict={"expect": [{"field": INV % ("A", "nut"), "delta": -2}], "exclusive": True})
        res = d.op("climb", brain="vault-demo")
        self.assertTrue(all(c["passed"] for c in res["controls"]), res)

        # a skill: restock bin A to 10 widgets
        sk = os.path.join(self.project, ".claude/learn/drafts/restock")
        os.makedirs(sk)
        with open(os.path.join(sk, "skill.py"), "w") as f:
            f.write("def run(ctx, target=10):\n"
                    "    snap = ctx.snapshot()\n"
                    "    have = snap.get('json:.vault/inventory.json#bins.A.widget', 0)\n"
                    "    if have < target:\n"
                    "        ctx.act('vault.add', bin='A', item='widget', qty=target - have)\n"
                    "    return {'had': have}\n")
        with open(os.path.join(sk, "skill.json"), "w") as f:
            json.dump({"uses_actions": ["vault.add"], "params": {"target": {"type": "integer"}},
                       "postcondition": [{"field": INV % ("A", "widget"), "op": "eq", "value": 10}]}, f)
        d.op("skill_submit", brain="vault-demo", draft="restock")
        for i in range(3):
            d.op("reset", brain="vault-demo", channel="shell")
            if i == 1:
                d.op("act", brain="vault-demo", control="vault.add", args={"bin": "A", "item": "widget", "qty": 3})
            r = d.op("skill_run", brain="vault-demo", skill="restock", args={"target": 10})
            self.assertTrue(r["counts_for_gate"], r)
        self.assertTrue(d.op("climb", brain="vault-demo", skill="restock")["passed"])

        # rung 9: graduation, signed by the human
        q = d.op("climb", brain="vault-demo")
        d.approve(q["queued"])
        st = d.op("status", brain="vault-demo")
        self.assertEqual(st["state"], "graduated")
        self.assertTrue(os.path.exists(os.path.join(self.project, ".claude/skills/learned-vault-demo/SKILL.md")))

        # bridge: operator (no AI in the loop) and agent
        op_tok = self.d.broker.operator_token
        listing = d.op_raw("bridge_list", token=op_tok)["result"]
        ops = {o["op"] for o in listing}
        self.assertIn("vault_count", ops)
        self.assertIn("skill_restock", ops)
        r = d.op_raw("execute", token=op_tok, brain="vault-demo", op="vault_count", args={"item": "widget"})
        self.assertTrue(r["ok"] and r["result"]["ok"], r)
        r = d.op_raw("execute", brain="vault-demo", op="vault_purge", args={})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "approval_required")
        r = d.op_raw("execute", token=op_tok, brain="vault-demo", op="vault_purge", args={})
        self.assertTrue(r["result"]["confirm_required"])

        # check-brain is clean
        from rasalearn.check import main as check_main
        self.assertEqual(check_main(["--project", self.project, "vault-demo"]), 0)

        # every target invocation carried a nonce (nothing bypassed the broker)
        with open(self.audit) as f:
            lines = [json.loads(x) for x in f if x.strip()]
        self.assertTrue(lines)
        self.assertTrue(all(x["nonce"] for x in lines), [x for x in lines if not x["nonce"]][:3])
        self.assertFalse(any(x["argv"][:1] == ["purge"] for x in lines))

        # tampering: a hand edit makes the guard fail closed and check-brain fail
        acts_path = os.path.join(self.project, "elements/domain-learned-vault-demo/content/model/actions.json")
        with open(acts_path) as f:
            acts = json.load(f)
        acts["controls"]["vault.purge"]["class"] = "reversible"
        with open(acts_path, "w") as f:
            json.dump(acts, f)
        with self.assertRaises(LearnError) as cm:
            d.op("act", brain="vault-demo", control="vault.count", args={"item": "widget"})
        self.assertEqual(cm.exception.code, "tampered")
        self.assertEqual(check_main(["--project", self.project, "vault-demo"]), 1)


if __name__ == "__main__":
    unittest.main()
