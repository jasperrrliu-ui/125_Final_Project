"""Offline checks for the web demo: archived replay, evaluation numbers, and a
live chat through the real graph, policy engine and gate with a scripted
interpreter (no model calls)."""

import unittest

from fastapi.testclient import TestClient

from frontend.server import create_app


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


class WebDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(create_app(interpreter=ScriptedInterpreter()))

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
        self.assertEqual(data["heldout"]["b"]["run_errors"], 3)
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


if __name__ == "__main__":
    unittest.main()
