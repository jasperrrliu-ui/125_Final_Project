# 125 Final Project: Retail Customer Service Agent

A course prototype of a policy-guided customer service agent for eight retail
request types. It uses [ABCD](https://github.com/asappresearch/abcd) as a source
of fictional conversations and policy text, then builds a separate, explicitly
simulated business database so the agent can query accounts, orders, products,
and coupon checkout attempts. No action changes a real store or payment system.

## Where to start

| Path | What it contains |
| --- | --- |
| [`raw_data/`](raw_data/README.md) | Unmodified ABCD files and source provenance. |
| [`processed_data/`](processed_data/README.md) | The complete raw-to-processed data lineage, 808-customer simulation, SQLite schema, and policy v1. |
| [`agent/`](agent/README.md) | LangGraph workflow, policy engine, read-only business tools, policy gate, simulated action ledger, and local coupon Oracle. |
| [`evaluation/`](evaluation/README.md) | CP1, CP2, and full-conversation test cases built from the synthetic database, and the harness that runs them. |
| [`docs/POLICY_V1.md`](docs/POLICY_V1.md) | Policy v1 (generated from `processed_data/policy/policy_v1.json`, the single source of truth). |
| [`docs/WORKFLOW.md`](docs/WORKFLOW.md) | Current workflow and the two business evaluation checkpoints. |
| [`docs/STATUS.md`](docs/STATUS.md) | Implemented components, verified results, limitations, and next work. |

## Data path

```text
ABCD raw conversations + scenario facts + guidelines
    |-- select eight request types, preserve original train/dev/test splits
    |-- regroup 1,148 selected conversations into 808 simulated customers
    |     while retaining source IDs, splits, and membership levels
    |-- construct account/order/item SQLite tables and synthetic identity values
    `-- policy v1: draft policy (not yet reviewed) transcribed from guidelines.json,
          each rule linked to its source path, plus general rules
          (identity, confirmation, decline vs handoff)

Separate project simulation: platform checkout records + mock merchant coupons
    -> local Oracle HTTP service (ABCD does not provide these records)
```

The smoke conversations and the 32 combined-request prompts are **synthetic
test inputs, not ABCD gold labels**. The 120 evaluation cases now have 128
reviewed reference labels in `evaluation/labels/reference_labels.jsonl`.
See the [data README](processed_data/README.md) for exact
counts, field provenance, schema decisions, and known gaps.

## Run locally

Use Python 3.11+ from the repository root. On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[llm]"
.\.venv\Scripts\python -m agent.retail_graph.smoke_agent --scripted
.\.venv\Scripts\python -m unittest -q agent.action_log.test_action_ledger agent.action_log.test_policy_gate agent.policy.test_engine agent.retail_tools.test_read_tools agent.retail_tools.test_check_coupon agent.retail_graph.test_graph agent.oracle_demo.test_core evaluation.test_cases evaluation.test_labeling evaluation.test_scoring evaluation.test_conversation evaluation.test_heldout
```

The scripted smoke runs ten multi-turn conversations covering all eight
intents through the compiled graph, the real policy engine and gate, actual
read-only SQLite tools, and a local Oracle HTTP server. It does **not**
measure LLM accuracy. The local Oracle and chat runtime databases are created
under ignored `outputs/`.

To evaluate the real interpreter on the 100 CP1/CP2 checkpoint cases, set
`OPENAI_API_KEY` locally and run:

```powershell
.\.venv\Scripts\python -m evaluation.run_model --model gpt-5.4-mini --layers cp1,cp2
```

Results and a failure report go under ignored `outputs/evaluation/`. Start
with `--limit 2` or `--case-id cp1-opening-01` for a small trial. Full
conversation simulation is still planned; see [evaluation](evaluation/README.md).

To rebuild the checked-in processed data from the original sources:

```powershell
.\.venv\Scripts\python scripts\build_synthetic_customers.py
.\.venv\Scripts\python scripts\render_policy_doc.py   # after editing policy_v1.json
```

The real-model smoke uses `gpt-5.4-mini` by default. Keep API credentials out
of Git; `run_live_smoke.ps1` prompts for a key without saving it. The current
backend is a prototype, and its smoke results are not a substitute for the
planned reviewed evaluation.

## Web demo

A one-page demo in `frontend/` shows the agent to a non-technical audience:

- **Demo** replays the archived held-out conversation `heldout-30` turn by
  turn (two requests in one message: one return completed, one upgrade
  refused by policy), then lets you chat live as one of five synthetic
  customers. "Show why" opens the facts, rule, and ledger behind each reply.
- **Evaluation** shows the checkpoint, dev-conversation, and held-out results,
  the A/B table, and every held-out case; clicking a case replays it.

```bash
pip install -e ".[llm,web]"
python3 -m frontend.server          # then open http://127.0.0.1:8000
```

Replay and evaluation read the archived runs in `evaluation/runs/` and need
no API key. Live chat calls the model and needs `OPENAI_API_KEY`: export it,
or copy `.env.example` to `.env` and put the key there. `.env` is git-ignored
and the server reads it at startup; the key stays on the server and is never
sent to the browser. Live chats
are kept locally under git-ignored `outputs/web/` (change with `--data-dir`):
the simulated action ledger, graph checkpoints, and one JSONL log per chat
with every turn's trace. "Past chats" reopens a chat, which can continue even
after a server restart. Nothing touches real orders. `python3 -m unittest frontend.test_server`
checks the API offline with a scripted interpreter.

## Current boundary

The core backend runs end to end on synthetic data. It verifies identity
(email, or name + zip), collects the order, item, or coupon, looks up records,
asks only for the facts the policy still needs, and then declines with a
reason, hands off, or offers options. Nothing is recorded until the customer
picks an option and says yes; the policy gate then re-checks it. The web
demo is for local use: it has no real authentication, and it keeps its own
structured traces instead of Langfuse. There is no ABCD gold set or real
coupon issuer. See [project status](docs/STATUS.md).
