"""Offline checks for the web demo: archived replay, evaluation numbers, and a
live chat through the real graph, policy engine and gate with a scripted
interpreter (no model calls)."""

from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

import os

from frontend.server import create_app, load_dotenv


class ScriptedInterpreter:
    TURNS = {
        "The Guess jeans came in the wrong color. Order 6034158258, email leo.reyes.0176@example.test.":
            {"identity": {"email": "leo.reyes.0176@example.test"},
             "requests": [{"intent": "return_color", "order_id": "6034158258",
                           "item_name": "Guess jeans"}]},
        "Yes, I have the receipt.": {"customer_facts": {"has_receipt": True}},
        "By mail, yes please go ahead.": {"selected_option": "return_by_mail",
                                          "confirmation": "yes"},
    }

    def extract(self, message, state):
        return self.TURNS[message]


class DotenvTests(unittest.TestCase):
    def test_reads_local_file_without_overriding_the_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("# comment\nexport RA_TEST_KEY='sk-test'\nRA_TEST_SET=file\n"
                            "RA_TEST_EMPTY=\n", encoding="utf-8")
            os.environ["RA_TEST_SET"] = "shell"
            try:
                self.assertEqual(load_dotenv(path), ["RA_TEST_KEY"])
                self.assertEqual(os.environ["RA_TEST_KEY"], "sk-test")
                self.assertEqual(os.environ["RA_TEST_SET"], "shell")
                self.assertNotIn("RA_TEST_EMPTY", os.environ)
            finally:
                for key in ("RA_TEST_KEY", "RA_TEST_SET"):
                    os.environ.pop(key, None)
        self.assertEqual(load_dotenv(Path("/nonexistent/.env")), [])


class WebDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name)
        cls.client = TestClient(create_app(interpreter=ScriptedInterpreter(), data_dir=cls.data))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_page_and_status(self):
        self.assertIn("Retail Policy Agent", self.client.get("/").text)
        self.assertTrue(self.client.get("/api/status").json()["live_chat"])

    def test_replay_places_ledger_rows_on_their_turns(self):
        data = self.client.get("/api/replay/heldout-30").json()
        self.assertTrue(data["passed"])
        self.assertEqual(len(data["turns"]), 3)
        last = data["turns"][-1]
        self.assertEqual({(r["request_id"], r["outcome"]) for r in last["ledger"]},
                         {("r1", "simulated"), ("r2", "declined")})
        self.assertNotIn("Simulation:", last["agent"])
        self.assertEqual(self.client.get("/api/replay/nope").status_code, 404)

    def test_evaluation_reads_archived_runs(self):
        data = self.client.get("/api/evaluation").json()
        self.assertEqual((data["heldout"]["a"]["passed"], data["heldout"]["a"]["total"]), (30, 30))
        self.assertEqual(data["heldout"]["b"]["run_errors"], 0)
        self.assertEqual(data["heldout"]["b"]["final_outcomes_correct"], 15)
        self.assertEqual(len(data["cases"]), 30)
        self.assertEqual((data["checkpoints"]["passed"], data["checkpoints"]["total"]), (99, 100))

    def test_live_chat_runs_the_real_policy_path(self):
        self.assertEqual(len(self.client.get("/api/customers").json()), 5)
        sid = self.client.post("/api/session").json()["session_id"]
        turns = []
        for message in ScriptedInterpreter.TURNS:
            res = self.client.post("/api/chat", json={"session_id": sid, "message": message})
            self.assertEqual(res.status_code, 200, res.text)
            turns.append(res.json()["turn"])
        self.assertIn("receipt", turns[0]["agent"].lower())
        self.assertEqual(turns[1]["decisions"][0]["rule_id"], "return_bronze")
        self.assertEqual(turns[1]["decisions"][0]["facts_used"]["has_receipt"]["source"], "customer")
        self.assertEqual([(r["action_type"], r["outcome"]) for r in turns[2]["ledger"]],
                         [("initiate_return", "simulated")])
        self.assertEqual([t["turn"] for t in turns], [1, 2, 3])

    def test_chats_are_kept_and_continue_after_a_restart(self):
        sid = self.client.post("/api/session").json()["session_id"]
        first, second, third = ScriptedInterpreter.TURNS
        self.client.post("/api/chat", json={"session_id": sid, "message": first,
                                            "customer": "conversation-03"})
        # A new app on the same data folder stands in for a server restart.
        restarted = TestClient(create_app(interpreter=ScriptedInterpreter(), data_dir=self.data))
        for message in (second, third):
            res = restarted.post("/api/chat", json={"session_id": sid, "message": message})
            self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["turn"]["turn"], 3)
        self.assertEqual(res.json()["turn"]["ledger"][0]["outcome"], "simulated")
        saved = restarted.get(f"/api/sessions/{sid}").json()
        self.assertEqual([t["customer"] for t in saved["turns"]], [first, second, third])
        self.assertEqual(saved["customer"], "conversation-03")
        summary = next(x for x in restarted.get("/api/sessions").json() if x["session_id"] == sid)
        self.assertEqual((summary["turns"], summary["actions"]), (3, 1))
        self.assertTrue((self.data / "action_events.sqlite").exists())

    def test_session_ids_cannot_reach_other_files(self):
        self.assertEqual(self.client.get("/api/sessions/..%2Fsecrets").status_code, 404)
        self.assertEqual(self.client.post("/api/chat", json={
            "session_id": "../x", "message": "hi"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
