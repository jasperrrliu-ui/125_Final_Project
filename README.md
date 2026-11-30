# Retail Policy Agent

A customer-service agent for eight retail request types (returns, order
changes, shipping speed, promo codes) that follows a written policy instead
of improvising. The model only reads what the customer says; a deterministic
policy engine decides what to ask and what is allowed; a gate re-checks every
action, and nothing is recorded until the customer explicitly says yes.

Data and policy come from [ABCD](https://github.com/asappresearch/abcd),
rebuilt into a simulated store database. No action touches a real store or
payment system.

## Results

| Evaluation | Result |
| --- | --- |
| Checkpoints: information gathering (CP1) and decisions (CP2), 100 cases | **99/100** |
| Full conversations with a simulated customer, 20 dev cases | **19/20**, 3.2 turns |
| Frozen held-out conversations, 30 cases, run once | **30/30**, 2.57 turns, 0 actions without consent |
| Ablation: policy in the prompt instead of the engine, same 30 cases | 12/30 (15/30 on final outcome) |

Details, every run, and caveats: [`results.md`](results.md).

## Try it

Python 3.11+, from the repository root:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[llm,web]"
cp .env.example .env        # put your OPENAI_API_KEY here; .env is git-ignored
python -m frontend.server   # open http://127.0.0.1:8000
```

- **Demo**: replay a recorded held-out conversation turn by turn (one message,
  two requests: a return completed, an upgrade refused by policy), then chat
  live as one of five synthetic customers. **Show why** opens the facts, the
  rule, and the ledger behind each reply. Past chats are kept locally under
  `outputs/web/` and can be reopened.
- **Evaluation**: the results above, the A/B table, and all 30 held-out
  cases; click one to replay it.

Replay and Evaluation work without an API key. Every command-line tool also
reads `.env`.

## How it works

```text
customer message
  -> understand   LLM fills a fixed schema: requests, identity, facts, choice, yes/no
  -> route        deterministic ladder: verify identity -> look up order -> ask for
                  missing facts -> policy engine decides (need / options / decline / handoff)
  -> query        read-only tools: customer, order, coupon (local Oracle)
  -> authorize    policy gate re-reads records, re-runs the engine, needs an explicit yes
  -> reply        and an append-only simulated action ledger
```

The policy lives in one file, [`policy_v1.json`](processed_data/policy/policy_v1.json)
(v1.2.0, rendered as [`docs/POLICY_V1.md`](docs/POLICY_V1.md)); every rule
cites the ABCD guideline it comes from. More: [`docs/WORKFLOW.md`](docs/WORKFLOW.md).

## Repository map

| Path | Contents |
| --- | --- |
| [`agent/`](agent/README.md) | LangGraph workflow, policy engine, read-only tools, policy gate, action ledger, local coupon Oracle |
| [`frontend/`](frontend/server.py) | Web demo: FastAPI server and a single static page |
| [`evaluation/`](evaluation/README.md) | Cases, labeling and audit scripts, runners, scorers, frozen held-out set, archived runs |
| [`processed_data/`](processed_data/README.md) | Simulated customers and orders (SQLite) and the policy file |
| [`raw_data/`](raw_data/README.md) | Unmodified ABCD files and provenance |
| [`scripts/`](scripts) | Rebuild the simulated database; render the policy document |
| [`docs/`](docs) | Policy, workflow, a dated project log ([`STATUS.md`](docs/STATUS.md)), and the midpoint presentation recording ([`midpoint_presentation.mp4`](docs/midpoint_presentation.mp4)) |

## Reproduce

```bash
python -m unittest discover -s agent -t . -q          # agent
python -m unittest discover -s evaluation -t . -q     # cases, labels, scorers
python -m unittest discover -s frontend -t . -q       # web demo, offline
python -m agent.retail_graph.smoke_agent --scripted   # 10 multi-turn conversations, no model

# With an API key (writes to git-ignored outputs/evaluation/):
python -m evaluation.run_model --layers cp1,cp2       # 100 checkpoint cases
python -m evaluation.run_conversations                # 20 dev conversations
```

The held-out set is frozen and is not run by default; see
[`evaluation/heldout/README.md`](evaluation/heldout/README.md). To rebuild the
data: `python scripts/build_synthetic_customers.py`, and after editing the
policy, `python scripts/render_policy_doc.py` then
`python -m evaluation.build_cases`.

## Changes since the proposal

- **Scope**: the three proposed request families (returns, promo codes,
  order changes) are now eight request types within them.
- **Evaluation**: the proposed 128 ABCD checkpoints became 100 checkpoints
  (CP1/CP2) built from the simulated database, plus 20 development and 30
  frozen held-out full conversations. Historical ABCD transcripts did not fit
  the agent's question order, so cases are built from simulated records
  instead. Full conversations are now part of the core evaluation.
- **Policy**: decisions moved out of the model prompt into a deterministic
  policy engine; the policy-in-the-prompt design is kept as ablation B.
- **Tracing**: Langfuse was not used. The graph records its own events
  (extractions, tool calls, facts used, ledger rows), which the evaluation
  scorers and the demo's **Show why** panel read directly.

## Limits

- Customers, orders, and coupon records are simulated; actions go to a
  simulated ledger. There is no real authentication.
- Evaluation customers are scripted simulators, not people.
- The held-out set was re-frozen once, before any run, after label review
  changed policy to 1.2.0. B used it twice; its first run is excluded because
  of a defect in B's fact interface.
- The web demo is for local use: it has no login or rate limit, so do not
  expose it publicly with your key.

## External resources

| Resource | Used for |
| --- | --- |
| [ABCD](https://github.com/asappresearch/abcd) (ASAPP Research, MIT license) | Scenario facts behind the simulated customers and orders; the agent guidelines the policy is transcribed from. Files are kept unmodified in [`raw_data/`](raw_data/SOURCE.md) with their license and checksums. |
| [τ-bench](https://github.com/sierra-research/tau-bench) retail policy (Sierra, 2024) | Model for the general rules G1–G4 (identity, one customer, explicit confirmation, decline vs handoff); no code reused. Tagged `tau_bench` in the policy. |
| [LangGraph](https://github.com/langchain-ai/langgraph) and `langgraph-checkpoint-sqlite` | Conversation graph and per-conversation state |
| [`langchain-openai`](https://github.com/langchain-ai/langchain) | Calling the OpenAI models |
| [FastAPI](https://fastapi.tiangolo.com/), Uvicorn, HTTPX | Web demo server and its tests |
| OpenAI `gpt-5.4-mini` | The agent's interpreter (reads customer messages into a fixed schema) and the ablation B decision call |
| OpenAI `gpt-6.2-sol` | Offline only: policy audit against the ABCD guidelines and independent reference labels, all reviewed by hand. Never used by the agent. |

The simulated database, coupon Oracle, policy engine, gate, ledger,
evaluation cases, customer simulator, scorers and web demo were written for
this project.
