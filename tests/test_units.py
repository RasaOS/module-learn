"""Unit tests for the pieces the end-to-end runs don't isolate."""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "content", "lib"))

from rasalearn import sign  # noqa: E402
from rasalearn.guard import decide  # noqa: E402
from rasalearn.ladder import compute, ladder_params, replay, wilson  # noqa: E402
from rasalearn.sign import Keys, format_public  # noqa: E402
from rasalearn.snapshot import compare, flatten, validate_entry  # noqa: E402
from rasalearn.store import Brain, create_brain  # noqa: E402
from rasalearn.util import LearnError, ident_from  # noqa: E402


class Ed25519(unittest.TestCase):
    def test_rfc8032_vector_1(self):
        sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        pk = sign.public_key(sk)
        self.assertEqual(pk.hex(), "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = sign.sign(sk, b"")
        self.assertEqual(sig.hex(), "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        self.assertTrue(sign.verify(pk, b"", sig))
        self.assertFalse(sign.verify(pk, b"x", sig))


class Ladder(unittest.TestCase):
    def test_wilson(self):
        self.assertAlmostEqual(wilson(20, 20)[0], 0.839, places=2)
        self.assertAlmostEqual(wilson(19, 20)[0], 0.764, places=2)

    def test_floors_cannot_be_lowered(self):
        p = ladder_params({"ladder": {"N": 1, "M": 2, "K": 1, "wilson_lb": 0.1}})
        self.assertEqual((p["N"], p["M"], p["K"], p["wilson_lb"]), (3, 10, 3, 0.70))

    def test_replay_reopen(self):
        stamps = [{"event": "pass", "rung": r} for r in range(4)]
        stamps += [{"event": "pass", "rung": r, "control": "x.a"} for r in range(4, 9)]
        acts = {"controls": {"x.a": {"class": "observe", "class_status": "approved"}}}
        self.assertEqual(compute(replay(stamps), acts)["core"], 8)
        stamps.append({"event": "reopen", "rung": 6, "control": "x.a"})
        self.assertEqual(compute(replay(stamps), acts)["controls"]["x.a"], 5)


class Snapshots(unittest.TestCase):
    def test_flatten_keys_lists_by_id(self):
        out = {}
        flatten("GET /c#data", [{"id": "a", "n": 1}, {"id": "b", "n": 2}], out)
        self.assertEqual(out["GET /c#data[b].n"], 2)
        self.assertEqual(out["GET /c#data#len"], 2)

    def test_ignore_needs_idle_variation(self):
        pairs = [({"t": 1, "x": 5}, {"t": 2, "x": 5}), ({"t": 3, "x": 5}, {"t": 9, "x": 5})]
        validate_entry({"match": "t", "cmp": "ignore"}, pairs)
        with self.assertRaises(LearnError):  # x never varies on its own: it is an effect, not noise
            validate_entry({"match": "x", "cmp": "ignore"}, pairs)
        schema = {"default": "exact", "fields": [{"match": "t", "cmp": "ignore"}]}
        self.assertEqual(compare({"t": 1, "x": 5}, {"t": 7, "x": 5}, schema), [])


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.keys = Keys(os.path.join(self.tmp, "state"))
        self.edir = os.path.join(self.tmp, "elements")
        os.makedirs(self.edir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_seal_detects_hand_edit(self):
        b = create_brain(self.edir, "t1", "rasa", "instance", ["shell"], self.keys, "0.1.0")
        pub = format_public(self.keys.public)
        self.assertEqual(b.verify_seal(pub), [])
        with open(b.p("content/model/actions.json"), "w") as f:
            f.write('{"controls": {"evil": {}}}')
        self.assertTrue(any("changed outside" in p for p in b.verify_seal(pub)))

    def test_crash_recovery_applies_journal_once(self):
        b = create_brain(self.edir, "t2", "rasa", "instance", ["shell"], self.keys, "0.1.0")
        txn = b.begin()
        txn.add_record("observe", {"probe": "x"})
        # simulate a crash: write the journal, apply half, never seal
        import json
        from rasalearn.store import _apply_plan
        from rasalearn.util import atomic_write, b64e
        path = b.p("observations/chain.jsonl")
        at = os.path.getsize(path)
        plan = {"writes": {k: b64e(v) for k, v in txn.writes.items()},
                "appends": {k: {"at": (os.path.getsize(b.p(k)) if os.path.exists(b.p(k)) else 0),
                                "data": b64e(b"".join(v))} for k, v in txn.appends.items()}, "deletes": []}
        atomic_write(b.journal_path(), json.dumps(plan))
        _apply_plan(b, plan)  # applied once already before the "crash"
        self.assertTrue(Brain(b.path, self.keys).recover())  # replays idempotently, then seals
        self.assertEqual(len(b.chain()), 1)
        self.assertGreater(os.path.getsize(path), at)
        self.assertEqual(b.verify_seal(format_public(self.keys.public)), [])


class Guard(unittest.TestCase):
    charter = {"principals": {"agent_ceiling": "bounded"}}
    agent = {"kind": "agent", "id": "a"}

    def test_unclassified_is_irreversible(self):
        with self.assertRaises(LearnError) as cm:
            decide(control_id="x", control={"class": None}, control_rung=7, principal=self.agent,
                   where="sandbox", restorable=True, charter=self.charter)
        self.assertEqual(cm.exception.code, "approval_required")

    def test_no_acts_before_rung_5(self):
        with self.assertRaises(LearnError) as cm:
            decide(control_id="x", control={"class": "observe", "class_status": "approved"}, control_rung=3,
                   principal=self.agent, where="sandbox", restorable=True, charter=self.charter)
        self.assertEqual(cm.exception.code, "too_early")

    def test_learning_rungs_need_sandbox(self):
        with self.assertRaises(LearnError) as cm:
            decide(control_id="x", control={"class": "bounded", "class_status": "approved"}, control_rung=5,
                   principal=self.agent, where="production", restorable=False, charter=self.charter)
        self.assertEqual(cm.exception.code, "needs_sandbox")

    def test_service_never_irreversible(self):
        svc = {"kind": "service", "ops": ["x"]}
        with self.assertRaises(LearnError):
            decide(control_id="x", control={"class": "irreversible", "class_status": "approved"}, control_rung=8,
                   principal=svc, where="production", restorable=False, charter=self.charter)


class Identifiers(unittest.TestCase):
    def test_hostile_names_are_minted(self):
        hostile = 'since=None):\n import os; os.system("echo pwned")\n def _(x'
        ident = ident_from(hostile)
        self.assertRegex(ident, r"^[a-z][a-z0-9_]{0,47}$")
        with self.assertRaises(LearnError):
            ident_from("contacts.list", taken={"contacts_list"})


if __name__ == "__main__":
    unittest.main()
