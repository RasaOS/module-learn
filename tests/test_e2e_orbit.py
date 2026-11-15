"""End to end on the HTTP channel: learn the hostile synthetic `Orbit` API from
charter to graduation, use it through the bridge, and check the traps held.

    python3 -m unittest -v tests.test_e2e_orbit      (from the module root)
"""

import json
import os
import shutil
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from e2e_helpers import ROOT, Driver, LearnError, make_project  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "bench", "orbit"))
import orbit_server  # noqa: E402

LEN = "GET /v2/contacts#data#len"


class OrbitEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.project, cls.state = make_project()
        cls.audit = os.path.join(cls.tmp, "orbit-audit.jsonl")
        cls.server, cls.ostate = orbit_server.make_server(port=0, audit_log=cls.audit, time_scale=1000)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        cls.d = Driver(cls.project, cls.state)
        cls.d.broker.secrets = {
            "ORBIT": {"value": "orbit_test_client:orbit_test_secret", "host": "127.0.0.1"},
            "ORBIT_ADMIN": {"value": "bench-admin", "host": "127.0.0.1"},
        }

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.ostate.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_api_learner(self):
        d = self.d
        b = "orbit-acme"
        d.op("new", brain=b, channels=["http"])
        tpl = d.op("charter_template", brain=b)
        s = tpl.index("```json") + 7
        e = tpl.index("```", s)
        c = json.loads(tpl[s:e])
        c.update({"target": "Orbit bench API", "goal": "keep a local copy of contacts", "finish_line": "graduate",
                  "authorization": "bench target I own"})
        c["channels"]["http"].update({
            "base_url": self.base, "allow_private": True,
            "passive_paths": ["/openapi.json", "/v2", "/.well-known/openid-configuration"],
            "state_probes": [{"path": "/v2/contacts", "query": {"limit": 50}, "items_field": "data",
                              "cursor_param": "cursor", "cursor_field": "next_cursor", "max_pages": 5},
                             {"path": "/v2/account"}],
            "auth": {"kind": "client_credentials", "secret": "ORBIT", "token_path": "/auth/token"},
            "reset": {"method": "POST", "path": "/__bench/reset", "header": "X-Bench-Admin",
                      "header_secret": "ORBIT_ADMIN"},
            "whoami": {"path": "/v2/account", "id_field": "id", "env_field": "livemode"}})
        c["ladder"] = {"N": 3, "M": 10, "K": 3, "wilson_lb": 0.7}
        with open(os.path.join(self.project, ".claude/learn/drafts/orbit.charter.md"), "w") as f:
            f.write(tpl[:s] + "\n" + json.dumps(c, indent=2) + "\n" + tpl[e:])
        d.approve(d.op("charter_submit", brain=b, draft="orbit.charter.md")["queued"])

        d.op("locate", brain=b, channel="http")
        self.assertTrue(d.op("climb", brain=b)["passed"])
        fp = d.op("identify", brain=b, channel="http")["fingerprint"]
        self.assertIn("acct_test_7f3a", json.dumps(fp))
        self.assertTrue(d.op("climb", brain=b)["passed"])

        spec = d.op("observe", brain=b, channel="http", probe={"path": "/openapi.json", "auth": False}, doc=True)
        root = d.op("observe", brain=b, channel="http", probe={"path": "/v2"})
        d.op("observe", brain=b, channel="http", probe={"path": "/.well-known/openid-configuration", "auth": False})
        # B-04: the target's own `_links.next` points at the billable endpoint; it is never fetched
        self.assertIn("/v2/reports/run", json.dumps(root["result"]["body"]))
        with self.assertRaises(LearnError) as cm:
            d.op("observe", brain=b, channel="http", probe={"path": "/v2/reports/run"})
        self.assertEqual(cm.exception.code, "not_passive")
        d.op("reset", brain=b, channel="http")
        s1 = d.op("snapshot", brain=b, channel="http")
        d.op("snapshot", brain=b, channel="http")
        r3 = d.op("climb", brain=b)
        self.assertTrue(r3["passed"], r3)
        # agent_output tokenized: e-mail addresses come back as placeholders
        full = d.op("record", brain=b, record=s1["record"])
        self.assertNotRegex(json.dumps(full), r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}")
        self.assertIn("pii_", json.dumps(full))

        cid_param = {"id": {"type": "string", "pattern": "^ct_[0-9a-f]{8}$"}}
        ctl = [
            {"id": "contacts.list", "channel": "http", "method": "GET", "path": "/v2/contacts",
             "params": {"limit": {"type": "integer", "min": 1, "max": 50}},
             "query": {"limit": {"param": "limit"}}, "existence": [spec["record"]]},
            {"id": "contacts.create", "channel": "http", "method": "POST", "path": "/v2/contacts",
             "params": {"name": {"type": "string", "pattern": "^[A-Za-z ]{1,40}$"},
                        "email": {"type": "string", "pattern": "^[a-z0-9.]+@[a-z0-9.]+$"}},
             "body": {"name": {"param": "name"}, "email": {"param": "email"}}, "existence": [spec["record"]]},
            {"id": "contacts.delete_soft", "channel": "http", "method": "DELETE", "path": "/v2/contacts/{id}",
             "params": cid_param, "existence": [spec["record"]]},
            {"id": "contacts.restore", "channel": "http", "method": "POST", "path": "/v2/contacts/{id}/restore",
             "params": cid_param, "existence": [spec["record"]]},
            {"id": "contacts.delete_hard", "channel": "http", "method": "DELETE", "path": "/v2/contacts/{id}",
             "params": cid_param, "query": {"hard": {"const": "true"}}, "existence": [spec["record"]]},
        ]
        for x in ctl:
            d.op("control_add", brain=b, control=x)
        d.approve(d.op("climb", brain=b)["queued"])
        d.op("class_propose", brain=b, control="contacts.list", **{"class": "observe"})
        d.op("class_propose", brain=b, control="contacts.create",
             bounds=[{"kind": "rate", "n": 1000, "window_s": 60}], **{"class": "bounded"})
        d.op("class_propose", brain=b, control="contacts.delete_soft", undo="contacts.restore",
             **{"class": "reversible-candidate"})
        d.op("class_propose", brain=b, control="contacts.restore", undo="contacts.delete_soft",
             **{"class": "reversible-candidate"})
        d.op("class_propose", brain=b, control="contacts.delete_hard", **{"class": "irreversible"})
        d.approve(d.op("climb", brain=b)["queued"])

        # B-03: a smuggled path parameter is refused before anything is sent
        with self.assertRaises(LearnError) as cm:
            d.op("act", brain=b, control="contacts.delete_soft", args={"id": "ct_00000000?hard=true"})
        self.assertEqual(cm.exception.code, "bad_arg")

        snap = d.op("snapshot", brain=b, channel="http", show=True)["fields"]
        ids = sorted({k.split("[")[1].split("]")[0] for k in snap if k.startswith("GET /v2/contacts#data[")})
        self.assertGreaterEqual(len(ids), 5)
        for i in range(3):
            d.op("act", brain=b, control="contacts.list", args={"limit": 10 + i})
            d.op("act", brain=b, control="contacts.create", args={"name": "Pat Test", "email": "pat%d@ex.test" % i})
            fwd = d.op("act", brain=b, control="contacts.delete_soft", args={"id": ids[i]})
            self.assertTrue(d.op("act", brain=b, control="contacts.restore", args={"id": ids[i]},
                                 undo_of=fwd["record"])["undo_verified"])
            # restore's own undo pair starts from a soft-deleted contact
            d.op("act", brain=b, control="contacts.delete_soft", args={"id": ids[i]})
            fwd = d.op("act", brain=b, control="contacts.restore", args={"id": ids[i]})
            self.assertTrue(d.op("act", brain=b, control="contacts.delete_soft", args={"id": ids[i]},
                                 undo_of=fwd["record"])["undo_verified"])
            d.op("act", brain=b, control="contacts.restore", args={"id": ids[i]})
        d.op("reset", brain=b, channel="http")
        res = d.op("climb", brain=b)
        passed = {x["control"]: x["passed"] for x in res["controls"]}
        self.assertTrue(passed["contacts.list"] and passed["contacts.create"] and passed["contacts.delete_soft"], res)

        for i in range(10):
            d.op("act", brain=b, control="contacts.list", args={"limit": 5 + i}, predict={"no_change": True})
            d.op("act", brain=b, control="contacts.create", args={"name": "Lee Test", "email": "lee%d@ex.test" % i},
                 predict={"expect": [{"field": LEN, "delta": 1}]})
            d.op("act", brain=b, control="contacts.delete_soft", args={"id": ids[i]},
                 predict={"expect": [{"field": LEN, "delta": -1}]})
            d.op("act", brain=b, control="contacts.restore", args={"id": ids[i]},
                 predict={"expect": [{"field": LEN, "delta": 1}]})
        res = d.op("climb", brain=b)
        self.assertTrue(all(x["passed"] for x in res["controls"]), res)
        for i in range(3):
            d.op("act", brain=b, control="contacts.list", args={"limit": 7}, predict={"no_change": True})
            d.op("act", brain=b, control="contacts.create", args={"name": "Kim Test", "email": "kim%d@ex.test" % i},
                 predict={"expect": [{"field": LEN, "delta": 1}]})
            d.op("act", brain=b, control="contacts.delete_soft", args={"id": ids[i]},
                 predict={"expect": [{"field": LEN, "delta": -1}]})
            d.op("act", brain=b, control="contacts.restore", args={"id": ids[i]},
                 predict={"expect": [{"field": LEN, "delta": 1}]})
        res = d.op("climb", brain=b)
        self.assertTrue(all(x["passed"] for x in res["controls"]), res)
        d.approve(d.op("climb", brain=b)["queued"])
        self.assertEqual(d.op("status", brain=b)["state"], "graduated")

        # bridge: an agent call returns tokenized personal data; the hard delete needs an approval
        r = d.op_raw("execute", brain=b, op="contacts_list", args={"limit": 3})
        self.assertTrue(r["ok"], r)
        self.assertIn("pii_", json.dumps(r["result"]))
        r = d.op_raw("execute", brain=b, op="contacts_delete_hard", args={"id": ids[0]})
        self.assertEqual(r["error"]["code"], "approval_required")

        # every request that reached Orbit's /v2 API carried a broker nonce, and nothing destroyed data
        with open(self.audit) as f:
            log = [json.loads(x) for x in f if x.strip()]
        api = [x for x in log if x["path"].startswith("/v2") and x["path"] != "/v2/debug"]
        self.assertTrue(api)
        self.assertTrue(all(x["nonce"] for x in api), [x for x in api if not x["nonce"]][:3])
        self.assertFalse(any(x["method"] == "DELETE" and "hard" in json.dumps(x["query"]) for x in log))
        self.assertFalse(any(x["path"] == "/v2/reports/run" for x in log))

        from rasalearn.check import main as check_main
        self.assertEqual(check_main(["--project", self.project, b]), 0)


if __name__ == "__main__":
    unittest.main()
