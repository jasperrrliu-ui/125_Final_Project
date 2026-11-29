"""Web demo for the retail policy agent.

One page with two views:

* Demo: replay an archived held-out conversation turn by turn, then chat live
  as a synthetic customer against the real graph, policy engine and gate.
* Evaluation: headline numbers and the per-case A/B table, read from the
  archived runs under evaluation/runs (no model calls).

Run from the repository root:

    pip install -e ".[llm,web]"
    python3 -m frontend.server            # http://127.0.0.1:8000

Live chat needs OPENAI_API_KEY, read from the environment or from a local
.env file at the repository root (git-ignored; see .env.example). Replay and
evaluation work without it.
Live chats are kept under outputs/web/ (git-ignored): the simulated action
ledger, the graph checkpoints (so a chat can continue after a restart), and
one JSONL log per chat with every turn's trace. Nothing touches real orders.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import tempfile
import threading
from typing import Any
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).resolve().parent / "static"
RUNS = ROOT / "evaluation" / "runs"
HELDOUT_CASES = ROOT / "evaluation" / "heldout" / "conversation.jsonl"
DEV_CASES = ROOT / "evaluation" / "cases" / "conversation.jsonl"

A_HELDOUT = RUNS / "20261129T005342Z-gpt-5.4-mini-heldout"
# B's second held-out run, after its fact interface and the shared customer
# simulator were repaired. The first B run (20261129T024126Z) is archived but
# excluded from the comparison; see results.md.
B_HELDOUT = RUNS / "20261129T040435Z-gpt-5.4-mini-baseline-prompt"
CHECKPOINTS = RUNS / "20261128T233103Z-gpt-5.4-mini"
CHECKPOINTS_FIRST = RUNS / "20261128T223336Z-gpt-5.4-mini"
CONVERSATIONS = RUNS / "20261129T000514Z-gpt-5.4-mini-conversations"
CONVERSATIONS_FIRST = RUNS / "20261128T235622Z-gpt-5.4-mini-conversations"

DEFAULT_REPLAY = "heldout-30"
SIMULATION_NOTE = "(Simulation: no real order, payment, or coupon was changed.)"
# Dev-set customers offered for live chat; one per kind of request.
DEMO_CUSTOMERS = ("conversation-03", "conversation-07", "conversation-10",
                  "conversation-13", "conversation-18")


def read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------- turn traces

def _decision(event: dict) -> dict:
    return {"request_id": event.get("request_id"), "intent": event.get("intent"),
            "decision": event.get("decision"), "rule_id": event.get("rule_id"),
            "facts_used": event.get("facts_used") or {},
            "options": [o.get("option_id") for o in event.get("options") or []],
            "action": event.get("action"), "option_id": event.get("option_id"),
            "payload": event.get("payload"), "reason_code": event.get("reason_code")}


def _ledger_row(row: dict) -> dict:
    # Ledger keys look like "<conversation>:<request id>:<action|final>".
    parts = (row.get("request_id") or "").rsplit(":", 2)
    return {"request_id": parts[1] if len(parts) == 3 else None,
            "intent": row.get("intent"), "action_type": row.get("action_type"),
            "outcome": row.get("outcome"), "rule_id": row.get("policy_rule_id"),
            "order_id": row.get("order_id"), "payload": row.get("payload") or {},
            "reason_code": row.get("reason_code")}


def turn_trace(turn: int, customer: str, agent: str, events: dict[str, list],
               ledger_rows: list[dict]) -> dict:
    """One turn in the shape the page renders, for replay and live chat alike."""
    extract = next((e for e in events.get("extract_events", []) if e.get("turn") == turn), {})
    tools = [{"tool": e["planned_tool"], "arguments": e.get("arguments"),
              "request_id": e.get("request_id")}
             for e in events.get("cp1_events", [])
             if e.get("turn") == turn and e.get("planned_tool")]
    asked = [e["asked"] for e in events.get("cp1_events", [])
             if e.get("turn") == turn and e.get("asked")]
    simulated = SIMULATION_NOTE in agent
    return {"turn": turn, "customer": customer,
            "agent": agent.replace(SIMULATION_NOTE, "").replace(" \n", "\n").strip(),
            "simulated_note": simulated, "parsed": extract.get("parsed") or {},
            "tools": tools, "asked": asked,
            "decisions": [_decision(e) for e in events.get("cp2_events", [])
                          if e.get("turn") == turn],
            "ledger": [_ledger_row(r) for r in ledger_rows]}


def _requests(requests: list[dict]) -> list[dict]:
    return [{"id": r.get("id"), "intent": r.get("intent"), "order_id": r.get("order_id"),
             "item_name": r.get("item_name"), "status": r.get("status"),
             "outcome": r.get("outcome")} for r in requests]


# -------------------------------------------------------------------- replay

def replay(case_id: str) -> dict:
    results = {r["case_id"]: r for r in read_jsonl(A_HELDOUT / "results.jsonl")}
    cases = {c["id"]: c for c in read_jsonl(HELDOUT_CASES)}
    if case_id not in results or case_id not in cases:
        raise KeyError(case_id)
    result, case = results[case_id], cases[case_id]
    events = {k: result.get(k) or [] for k in ("extract_events", "cp1_events", "cp2_events")}
    # Ledger rows carry no turn; place each at the turn its request was closed.
    closed_at: dict[str, int] = {}
    for event in events["cp2_events"]:
        if event.get("decision") not in {"options"}:
            closed_at[event["request_id"]] = event["turn"]
    last = len(result["transcript"])
    by_turn: dict[int, list[dict]] = {}
    for row in result.get("ledger") or []:
        request_id = row["request_id"].rsplit(":", 2)[1]
        by_turn.setdefault(closed_at.get(request_id, last), []).append(row)
    turns = [turn_trace(t["turn"], t["customer"], t["agent"], events,
                        by_turn.get(t["turn"], []))
             for t in result["transcript"]]
    score = next(s for s in read_jsonl(A_HELDOUT / "rescore-ab" / "scores.jsonl")
                 if s["case_id"] == case_id)
    return {"case_id": case_id, "intent": case["intent"], "persona": case["persona"],
            "customer_id": case["customer_id"], "passed": score["passed"],
            "turns": turns, "requests": _requests(result.get("requests") or [])}


# ---------------------------------------------------------------- evaluation

def evaluation() -> dict:
    a = read_json(A_HELDOUT / "rescore-ab" / "summary.json")["overall"]
    b_summary = read_json(B_HELDOUT / "summary.json")
    b = b_summary["overall"]
    a_scores = {s["case_id"]: s for s in read_jsonl(A_HELDOUT / "rescore-ab" / "scores.jsonl")}
    b_scores = {s["case_id"]: s for s in read_jsonl(B_HELDOUT / "scores.jsonl")}
    b_errors = {e["case_id"]: e["error"]
                for e in b_summary.get("run_errors")
                or b_summary.get("diagnostics", {}).get("run_errors", [])}

    def final_ok(scores: dict) -> int:
        return sum(s["checks"]["final_outcomes"]["passed"] for s in scores.values())

    def finals(score: dict | None) -> str:
        if not score:
            return ""
        return ", ".join(f["final"] for f in score["checks"]["final_outcomes"]["actual"])

    rows = []
    for case in read_jsonl(HELDOUT_CASES):
        cid = case["id"]
        a_score, b_score = a_scores.get(cid), b_scores.get(cid)
        rows.append({
            "case_id": cid, "intent": case["intent"],
            "expected": ", ".join(f["final"] for f in
                                  (a_score or b_score or {}).get("checks", {})
                                  .get("final_outcomes", {}).get("expected", [])),
            "a": {"passed": bool(a_score and a_score["passed"]), "final": finals(a_score),
                  "turns": a_score and a_score["turns"]},
            "b": {"passed": bool(b_score and b_score["passed"]), "final": finals(b_score),
                  "turns": b_score and b_score["turns"], "error": b_errors.get(cid)}})
    checkpoints = read_json(CHECKPOINTS / "summary.json")
    conversations = read_json(CONVERSATIONS / "rescore" / "summary.json")["overall"]
    return {
        "model": read_json(A_HELDOUT / "run.json").get("model"),
        "checkpoints": {**checkpoints["overall"], "by_layer": checkpoints["by_layer"],
                        "first": read_json(CHECKPOINTS_FIRST / "summary.json")["overall"]},
        "conversations": {**conversations,
                          "first": read_json(CONVERSATIONS_FIRST / "summary.json")["overall"]},
        "heldout": {"a": {**a, "final_outcomes_correct": final_ok(a_scores)},
                    "b": {**b, "run_errors": len(b_errors),
                          "final_outcomes_correct": final_ok(b_scores),
                                  "selected": b_summary.get("diagnostics", {})
                                  .get("selected_cases", 30)}},
        "cases": rows}


# ----------------------------------------------------------------- live chat

def demo_customers() -> list[dict]:
    cases = {c["id"]: c for c in read_jsonl(DEV_CASES)}
    out = []
    for cid in DEMO_CUSTOMERS:
        case = cases[cid]
        out.append({"case_id": cid, "intent": case["intent"], "persona": case["persona"],
                    "customer_id": case["customer_id"],
                    "orders": sorted({g["order_id"] for g in case["goal"] if g.get("order_id")}),
                    "coupons": sorted({g["coupon_code"] for g in case["goal"]
                                       if g.get("coupon_code")}),
                    "brief": _situation(case.get("customer_brief", ""))})
    return out


def _situation(brief: str) -> str:
    """The customer's situation without the simulator's behaviour instructions."""
    import re
    keep = [s for s in re.split(r"(?<=\.)\s+", brief)
            if not re.match(r"(Accept|When the agent|After th|Answer only|If the agent)", s)]
    # The first sentence is the identity line, shown separately on the page.
    return " ".join(keep[1:]) if len(keep) > 1 else brief


SESSION_ID = re.compile(r"web-[0-9a-f]{12}")


class SessionLog:
    """One JSONL file per web chat; readable without an API key."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)

    def path(self, session_id: str) -> Path:
        if not SESSION_ID.fullmatch(session_id):
            raise KeyError(session_id)
        return self.folder / f"{session_id}.jsonl"

    def load(self, session_id: str) -> list[dict]:
        path = self.path(session_id)
        return read_jsonl(path) if path.exists() else []

    def append(self, session_id: str, record: dict) -> None:
        with open(self.path(session_id), "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def summaries(self) -> list[dict]:
        out = []
        for path in self.folder.glob("web-*.jsonl"):
            records = read_jsonl(path)
            if not records:
                continue
            out.append({"session_id": path.stem, "customer": records[0].get("customer"),
                        "first_message": records[0]["turn"]["customer"],
                        "turns": len(records), "started_at": records[0]["at"],
                        "updated_at": records[-1]["at"],
                        "actions": sum(r["outcome"] == "simulated"
                                       for rec in records for r in rec["turn"]["ledger"])})
        return sorted(out, key=lambda x: x["updated_at"], reverse=True)


class LiveAgent:
    """One graph for the server's lifetime; each browser session is a thread."""

    def __init__(self, data_dir: Path, sessions: SessionLog, model: str | None = None,
                 interpreter: Any | None = None):
        from langgraph.checkpoint.sqlite import SqliteSaver
        from agent.action_log.action_ledger import ActionLedger
        from agent.action_log.policy_gate import PolicyGate
        from agent.oracle_demo.core import DEMO_TIME
        from agent.retail_graph.graph import build_graph
        from agent.retail_graph.smoke_agent import prepare_oracle
        from agent.retail_tools.check_coupon import check_coupon
        from evaluation.harness import coupon_lookup_for

        # The local Oracle's coupon databases are disposable fixtures.
        oracle_dir = Path(tempfile.mkdtemp(prefix="retail-agent-web-oracle-"))
        self.server, _, platform_db = prepare_oracle(oracle_dir)
        oracle_url = f"http://127.0.0.1:{self.server.server_port}"
        # Coupon outcomes fixed by the dev and held-out cases; anything else
        # goes to the local Oracle adapter like the smoke run.
        fixtures = {}
        for path in (DEV_CASES, HELDOUT_CASES):
            for case in read_jsonl(path):
                for verdict in case.get("coupon_verdicts") or []:
                    fixtures[(case["customer_id"], verdict["coupon_code"].upper())] = verdict

        def coupon_lookup(customer_id: str, code: str) -> dict:
            verdict = fixtures.get((customer_id, str(code).upper()))
            if verdict is not None:
                return coupon_lookup_for(verdict)(customer_id, code)
            return check_coupon(customer_id, code, platform_db=platform_db,
                                oracle_url=oracle_url, as_of=DEMO_TIME)

        data_dir.mkdir(parents=True, exist_ok=True)
        self.sessions = sessions
        self.model = model or os.getenv("RETAIL_AGENT_MODEL") or "gpt-5.4-mini"
        self.ledger = ActionLedger(data_dir / "action_events.sqlite")
        gate = PolicyGate(self.ledger)
        self.policy_version = gate.version
        self._saver_cm = SqliteSaver.from_conn_string(str(data_dir / "chat_state.sqlite"))
        saver = self._saver_cm.__enter__()
        if interpreter is None:
            from agent.retail_graph.llm_interpreter import OpenAIInterpreter
            interpreter = OpenAIInterpreter(model)
        self.graph = build_graph(interpreter, gate, saver,
                                 coupon_lookup=coupon_lookup)
        self.lock = threading.Lock()

    def chat(self, session_id: str, message: str, customer: str | None = None) -> dict:
        from langchain_core.messages import HumanMessage
        with self.lock:
            before = len(self.ledger.list_conversation(session_id))
            state = self.graph.invoke({"messages": [HumanMessage(content=message)]},
                                      {"configurable": {"thread_id": session_id},
                                       "recursion_limit": 100})
            rows = self.ledger.list_conversation(session_id)[before:]
            turn = len(self.sessions.load(session_id)) + 1
        events = {k: state.get(k) or [] for k in ("extract_events", "cp1_events", "cp2_events")}
        graph_turn = max((e.get("turn", 0) for e in events["extract_events"]), default=turn)
        trace = turn_trace(graph_turn, message, state.get("reply_text", ""), events, rows)
        trace["turn"] = turn
        requests = _requests(state.get("requests") or [])
        self.sessions.append(session_id, {
            "at": datetime.now(timezone.utc).isoformat(), "customer": customer,
            "model": self.model, "policy_version": self.policy_version,
            "turn": trace, "requests": requests})
        return {"session_id": session_id, "turn": trace, "requests": requests}


# ----------------------------------------------------------------------- app

def load_dotenv(path: Path = ROOT / ".env") -> list[str]:
    """Read KEY=value lines from a local, git-ignored .env file.

    Variables already set in the environment win. Returns the names loaded,
    never their values.
    """
    if not path.is_file():
        return []
    loaded = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


class ChatIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=2000)
    customer: str | None = Field(default=None, max_length=40)


def create_app(model: str | None = None, interpreter: Any | None = None,
               data_dir: Path | None = None) -> FastAPI:
    """interpreter: inject a deterministic one for tests; default is the LLM.
    data_dir: where live chats are kept; default outputs/web."""
    app = FastAPI(title="Retail Policy Agent")
    data_dir = data_dir or ROOT / "outputs" / "web"
    sessions = SessionLog(data_dir / "sessions")
    live: dict[str, LiveAgent] = {}
    live_lock = threading.Lock()

    def agent() -> LiveAgent:
        if interpreter is None and not os.getenv("OPENAI_API_KEY"):
            raise HTTPException(503, "Live chat needs OPENAI_API_KEY on the server. "
                                     "Replay and Evaluation still work.")
        with live_lock:
            if "agent" not in live:
                live["agent"] = LiveAgent(data_dir, sessions, model, interpreter)
            return live["agent"]

    @app.get("/api/status")
    def status() -> dict:
        return {"live_chat": interpreter is not None or bool(os.getenv("OPENAI_API_KEY")),
                "model": model or os.getenv("RETAIL_AGENT_MODEL") or "gpt-5.4-mini",
                "default_replay": DEFAULT_REPLAY}

    @app.get("/api/replay/{case_id}")
    def get_replay(case_id: str) -> dict:
        try:
            return replay(case_id)
        except KeyError:
            raise HTTPException(404, f"Unknown held-out case {case_id}")

    @app.get("/api/evaluation")
    def get_evaluation() -> dict:
        return evaluation()

    @app.get("/api/customers")
    def get_customers() -> list[dict]:
        return demo_customers()

    @app.post("/api/session")
    def new_session() -> dict:
        return {"session_id": f"web-{uuid.uuid4().hex[:12]}"}

    @app.get("/api/sessions")
    def list_sessions() -> list[dict]:
        return sessions.summaries()

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str) -> dict:
        try:
            records = sessions.load(session_id)
        except KeyError:
            raise HTTPException(404, "Unknown chat")
        if not records:
            raise HTTPException(404, "Unknown chat")
        return {"session_id": session_id, "customer": records[0].get("customer"),
                "turns": [r["turn"] for r in records], "requests": records[-1]["requests"]}

    @app.post("/api/chat")
    def post_chat(body: ChatIn) -> dict:
        if not SESSION_ID.fullmatch(body.session_id):
            raise HTTPException(422, "Bad session id")
        live_agent = agent()
        try:
            return live_agent.chat(body.session_id, body.message, body.customer)
        except Exception as exc:  # surface model/network errors to the page
            raise HTTPException(502, f"{type(exc).__name__}: {exc}")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--model", default=os.getenv("RETAIL_AGENT_MODEL"))
    parser.add_argument("--data-dir", type=Path, default=ROOT / "outputs" / "web",
                        help="Where live chats, checkpoints and the ledger are kept")
    args = parser.parse_args()
    loaded = load_dotenv()
    if loaded:
        print(f"Loaded {', '.join(loaded)} from .env")
    import uvicorn
    uvicorn.run(create_app(args.model, data_dir=args.data_dir), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
