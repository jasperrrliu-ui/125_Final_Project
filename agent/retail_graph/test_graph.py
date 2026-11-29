"""LangGraph routing, persistence, confirmation, and policy-gate integration."""

from pathlib import Path
import tempfile
import unittest

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.sqlite import SqliteSaver

from agent.action_log.action_ledger import ActionLedger
from agent.action_log.policy_gate import PolicyGate
from agent.retail_graph.graph import (_checked_consent, _recover_pending_answer,
                                      build_graph, match_item,
                                      normalize_coupon_code, normalize_order_id)
from agent.retail_graph.llm_interpreter import OpenAIInterpreter, TurnExtraction


FELIX = {"email": "felix.hayes.0300@example.test"}  # guest; 0066041981 is Order Received


class ScriptedInterpreter:
    """Predictable test double keyed by message text."""

    replies = {
        "cancel": {"requests": [{"intent": "manage_cancel"}]},
        "id": {"identity": FELIX},
        "account only": {"identity": {"account_id": "ACCT-000300"}},
        "order": {"fields": {"order_id": "0066041981"}},
        "yes": {"confirmation": "yes"},
        "Maybe, I guess.": {"confirmation": "yes"},
        "Yes, do it.": {},
        "no": {"confirmation": "no"},
        "drop it": {"withdraw_active_request": True},
        "cancel all": {"identity": FELIX,
                       "requests": [{"intent": "manage_cancel", "order_id": "0066041981"}]},
        "cancel and downgrade": {"identity": FELIX, "requests": [
            {"intent": "manage_cancel", "order_id": "0066041981"},
            {"intent": "manage_downgrade", "order_id": "0066041981"}]},
        "two orders with copied fields": {"identity": FELIX, "requests": [
            {"intent": "manage_cancel", "order_id": "0066041981"},
            {"intent": "manage_downgrade", "order_id": "9999999999"}],
            "fields": {"order_id": "9999999999"}},
        "password": {"out_of_scope": "reset my password"},
        "other customer": {"identity": {"email": "eli.gray.0001@example.test"}},
    }

    def extract(self, message, state):
        return self.replies.get(message, {})


class RetailGraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder = Path(self.tmp.name)
        self.ledger = ActionLedger(folder / "actions.sqlite")
        self.gate = PolicyGate(self.ledger)
        self.saver_context = SqliteSaver.from_conn_string(str(folder / "checkpoints.sqlite"))
        self.saver = self.saver_context.__enter__()
        self.addCleanup(lambda: self.saver_context.__exit__(None, None, None))
        self.graph = build_graph(ScriptedInterpreter(), self.gate, self.saver,
                                 coupon_lookup=lambda c, code: {"status": "not_found"})

    def send(self, thread_id, text):
        return self.graph.invoke({"messages": [HumanMessage(content=text)]},
                                 {"configurable": {"thread_id": thread_id}})

    def test_multi_turn_chat_asks_offers_confirms_and_records_once(self):
        self.assertIn("verify your identity", self.send("t1", "cancel")["reply_text"])
        waiting = self.send("t1", "id")
        self.assertIn("order ID", waiting["reply_text"])
        self.assertEqual(waiting["pending_question"],
                         {"request_id": "r1", "asked": "order_id"})
        self.assertEqual(OpenAIInterpreter.conversation_context(waiting)
                         ["pending_question"], waiting["pending_question"])
        offer = self.send("t1", "order")
        self.assertIn("refund $84.00", offer["reply_text"])
        self.assertEqual(self.ledger.list_conversation("t1"), [])  # nothing before yes
        done = self.send("t1", "yes")
        self.assertIn("Done.", done["reply_text"])
        self.assertEqual(done["requests"][0]["status"], "resolved")
        events = self.ledger.list_conversation("t1")
        self.assertEqual([(e["outcome"], e["policy_rule_id"]) for e in events],
                         [("simulated", "cancel_order_received")])
        tools = [e["planned_tool"] for e in done["cp1_events"] if e["planned_tool"]]
        self.assertEqual(tools, ["verify_customer", "lookup_order"])

    def test_events_record_turns_extraction_arguments_and_facts(self):
        for text in ("cancel", "id", "order", "yes"):
            done = self.send("t9", text)

        extracts = done["extract_events"]
        self.assertEqual([e["turn"] for e in extracts], [1, 2, 3, 4])
        self.assertEqual(extracts[0]["raised_request_ids"], ["r1"])
        self.assertEqual(extracts[2]["parsed"], {"fields": {"order_id": "0066041981"}})
        self.assertEqual(extracts[2]["applied_to_request_id"], "r1")

        queries = [e for e in done["cp1_events"] if e["planned_tool"]]
        self.assertEqual([(e["turn"], e["planned_tool"], e["arguments"]) for e in queries],
                         [(2, "verify_customer", FELIX),
                          (3, "lookup_order", {"order_id": "0066041981"})])

        offer, action = done["cp2_events"]
        self.assertEqual((offer["turn"], offer["decision"]), (3, "options"))
        self.assertEqual(offer["facts_used"],
                         {"shipping_status": {"value": "order received", "source": "system"}})
        self.assertTrue(all({"option_id", "action", "payload"} <= set(o)
                            for o in offer["options"]))
        self.assertEqual((action["turn"], action["decision"], action["confirmed"]),
                         (4, "authorize", True))
        self.assertEqual(action["payload"], offer["options"][0]["payload"])

    def test_account_id_alone_is_not_identity(self):
        self.send("t2", "cancel")
        result = self.send("t2", "account only")
        self.assertIsNone(result.get("customer_id"))
        self.assertIn("verify your identity", result["reply_text"])

    def test_customer_can_say_no(self):
        self.send("t3", "cancel all")
        result = self.send("t3", "no")
        self.assertEqual(result["requests"][0]["status"], "customer_declined")
        self.assertEqual(self.ledger.list_conversation("t3")[0]["outcome"], "customer_declined")

    def test_customer_can_withdraw_while_waiting(self):
        self.send("t4", "cancel")
        result = self.send("t4", "drop it")
        self.assertEqual(result["requests"][0]["status"], "customer_declined")

    def test_consent_check_rejects_tentative_choice_and_recovers_explicit_replies(self):
        offered = {"requests": [{"status": "offered"}]}
        self.assertNotIn("confirmation", _checked_consent(
            "Mail it back, I guess.", {"confirmation": "yes"}, offered))
        self.assertNotIn("confirmation", _checked_consent(
            "Yes, but not now.", {"confirmation": "yes"}, offered))
        self.assertEqual(_checked_consent("Yes, do it.", {}, offered)["confirmation"], "yes")
        self.assertEqual(_checked_consent("No, don't change anything.", {}, offered)
                         ["confirmation"], "no")
        self.assertTrue(_checked_consent("Actually, never mind, forget it.", {}, offered)
                        ["withdraw_active_request"])
        waiting = {"requests": [{"status": "waiting"}]}
        self.assertNotIn("withdraw_active_request", _checked_consent(
            "I don't have the number with me right now.",
            {"withdraw_active_request": True, "confirmation": "no"}, waiting))

    def test_choice_must_be_grounded_in_customer_message(self):
        offered = {"requests": [{"status": "offered", "offered_options": [
            {"option_id": "return_by_mail"}, {"option_id": "return_in_store"},
            {"option_id": "return_drop_off"}]}]}
        guessed = _checked_consent("Yes please.",
                                  {"confirmation": "yes", "selected_option": "return_by_mail"},
                                  offered)
        self.assertEqual(guessed, {"confirmation": "yes"})
        chosen = _checked_consent("By mail is fine, go ahead.",
                                 {"confirmation": "yes", "selected_option": "return_by_mail"},
                                 offered)
        self.assertEqual(chosen["selected_option"], "return_by_mail")
        self.assertEqual(chosen["confirmation"], "yes")
        ordinal_choice = _checked_consent(
            "The first option, yes, please go ahead.",
            {"confirmation": "yes", "selected_option": "return_by_mail"}, offered)
        self.assertEqual(ordinal_choice["selected_option"], "return_by_mail")
        self.assertEqual(ordinal_choice["confirmation"], "yes")
        offered["requests"][0]["selected_option_id"] = "return_in_store"
        self.assertEqual(_checked_consent("Yes please.",
                                         {"confirmation": "yes", "selected_option": "return_by_mail"},
                                         offered), {"confirmation": "yes"})

    def test_search_key_normalizers_and_nullable_empty_sections(self):
        self.assertEqual(normalize_order_id("#9844391353"), "9844391353")
        self.assertEqual(normalize_order_id("124 657 2567"), "1246572567")
        self.assertEqual(normalize_order_id("12345"), "12345")
        self.assertEqual(normalize_coupon_code("save19"), "SAVE19")
        self.assertEqual(normalize_coupon_code("SAVE-97"), "SAVE97")
        self.assertEqual(normalize_coupon_code("OTHER-97"), "OTHER-97")
        parsed = TurnExtraction.model_validate({"identity": None, "customer_facts": None})
        self.assertIsNone(parsed.identity)
        self.assertIsNone(parsed.customer_facts)

    def test_pending_answer_fallback_does_not_guess(self):
        waiting = {"pending_question": {"request_id": "r1", "asked": "order_id"},
                   "requests": [{"id": "r1", "status": "waiting"}]}
        self.assertEqual(_recover_pending_answer(
            "I don't have the number with me.", {}, waiting), {})
        self.assertEqual(_recover_pending_answer(
            "12345", {}, waiting), {})
        self.assertEqual(_recover_pending_answer(
            "1234567890", {"requests": [{"intent": "manage_cancel"}]}, waiting),
            {"requests": [{"intent": "manage_cancel"}]})

    def test_tentative_reply_never_writes_and_clear_yes_can_finish(self):
        self.send("t-consent", "cancel all")
        waiting = self.send("t-consent", "Maybe, I guess.")
        self.assertEqual(waiting["requests"][0]["status"], "offered")
        self.assertEqual(self.ledger.list_conversation("t-consent"), [])
        done = self.send("t-consent", "Yes, do it.")
        self.assertEqual(done["requests"][0]["status"], "resolved")
        self.assertEqual(len(self.ledger.list_conversation("t-consent")), 1)

    def test_two_requests_are_handled_in_turn(self):
        first = self.send("t5", "cancel and downgrade")
        self.assertEqual([r["status"] for r in first["requests"]], ["offered", "open"])
        second = self.send("t5", "yes")
        self.assertEqual([r["status"] for r in second["requests"]], ["resolved", "offered"])
        third = self.send("t5", "yes")
        self.assertEqual([r["status"] for r in third["requests"]], ["resolved", "resolved"])
        self.assertEqual(len(self.ledger.list_conversation("t5")), 2)

    def test_second_request_fields_do_not_overwrite_first_request(self):
        state = self.send("t5x", "two orders with copied fields")
        self.assertEqual([r["order_id"] for r in state["requests"]],
                         ["0066041981", "9999999999"])
        self.assertEqual(state["requests"][0]["status"], "offered")
        lookups = [e["arguments"] for e in state["cp1_events"]
                   if e["planned_tool"] == "lookup_order"]
        self.assertEqual(lookups, [{"order_id": "0066041981"}])

    def test_out_of_scope_is_answered_immediately(self):
        self.send("t6", "cancel all")
        result = self.send("t6", "password")
        self.assertIn("reset my password", result["reply_text"])
        self.assertEqual(self.ledger.list_conversation("t6")[0]["outcome"], "handoff")
        self.assertEqual(result["requests"][0]["status"], "offered")  # cancel still waits

    def test_verified_identity_is_locked(self):
        self.send("t7", "cancel all")
        result = self.send("t7", "other customer")
        self.assertIn("already verified", result["reply_text"])
        self.assertEqual(result["customer_id"], "C0300")

    def test_thread_isolation(self):
        self.send("t8a", "cancel all")
        other = self.send("t8b", "yes")
        self.assertEqual(other["requests"], [])
        self.assertEqual(self.ledger.list_conversation("t8b"), [])

    def test_item_name_matching(self):
        items = [{"item_index": 0, "name": "guess_jacket"},
                 {"item_index": 1, "name": "tommy_hilfiger shirt"}]
        self.assertEqual(match_item("the jacket", items), 0)
        self.assertEqual(match_item("Tommy Hilfiger shirt", items), 1)
        self.assertIsNone(match_item("jeans", items))
        self.assertIsNone(match_item("guess", [*items, {"item_index": 2, "name": "guess jeans"}]))


if __name__ == "__main__":
    unittest.main()

