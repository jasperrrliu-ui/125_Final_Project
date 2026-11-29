# Evaluation cases

Test cases for the two checkpoints and for full conversations defined in
[`docs/WORKFLOW.md`](../docs/WORKFLOW.md). They are built from the synthetic
retail database, using only orders from the ABCD **test and dev** splits
(210 orders whose customer can be verified by email).

| File | Cases | Categories |
| --- | ---: | --- |
| `cases/cp1.jsonl` | 60 | opening message (24: each intent three ways), two requests in one message (6), request plus something out of scope (2), identity answers (8), order ID answers (8), which item (4), coupon code (4), correction after an offer (4) |
| `cases/cp2.jsonl` | 40 | one decision per policy rule plus a missing-record handoff (17), answers to the receipt question (8), choice and consent after an offer (15) |
| `cases/conversation.jsonl` | 20 | 16 single-request scenarios (two per intent: accept, refuse, withdraw, receipt yes/no, declined by policy) and 4 with two requests |

Every policy-v1 rule is covered by at least one CP2 case.

## How a checkpoint case works

A CP1 or CP2 case is a scripted **prefix** (customer messages with their
correct extractions) that brings the graph to a **stop point**, such as
`identity`, `order_id`, `facts:has_receipt`, or `choose_and_confirm`, plus
one new customer **message**. `harness.run_case` replays the prefix with its
scripted extractions, so the state is always the same, and sends only the
case message to the interpreter under test.

Expected results are not typed by hand. `build_cases.py` sends the case's
expected extraction (what a correct reading of the message gives) through
the real graph and stores the events it produces. Each case also states what
its author intended (for example "no action is written", or "the agent asks
for identity again"), and the build fails if the graph disagrees.

Main fields:

| Field | Meaning |
| --- | --- |
| `prefix`, `stop_point`, `message` | The scripted turns, where they stop, and the message under test. |
| `true_facts` | The facts of the case, including ones only the customer knows (`has_receipt`) and the Oracle verdict for promo cases. |
| `coupon_verdict` | The Oracle result the coupon tool returns in this case. |
| `expected.extraction` | A correct reading of the message, in the interpreter's output shape. |
| `expected.items` | Which order item each spoken item name refers to; score by the resolved item, not the words. |
| `expected.cp1` | The steps the agent takes this turn: tool and arguments, or what it asks. |
| `expected.cp2` | Decisions this turn: kind, rule, `facts_used`, options with payloads, or the authorization. |
| `expected.ledger`, `expected.action_written` | Ledger rows written this turn; whether an action was executed. |
| `label_status` | `derived_from_construction` (CP1) or `provisional_engine` (CP2 and conversations). |
| `notes` | Scoring notes, for example "expected order_id is the digits only". |

Scoring rule from label review: when options have been offered, a refusal
(`confirmation: no`) and dropping the request (`withdraw_active_request: true`)
lead to the same outcome, so the scorer accepts either.
CP1 is scored on the resolved request (order, item, coupon, identity, facts,
choice) rather than on where a value sits in the extraction: a value given
with a new request may also appear in `fields` for that same request.
When one message starts multiple requests, the graph ignores top-level
`fields`; each new request's own targets remain authoritative.
The graph also records the question it last asked as `pending_question`. Before
querying, it canonicalizes ten-digit order IDs with display separators and
uppercases promo codes (including the demo's `SAVE-97` spelling). When the
interpreter leaves an expected order or item answer blank, the graph recovers
only an unambiguous value from the customer's message and current order.
`extract_events` keeps both the applied `parsed` fields and `raw_parsed`
interpreter output for review.
Empty identity, field, and customer-fact sections may be `null` in model
output; the interpreter treats them as absent instead of failing the run.

A conversation case gives a simulated customer a `customer_brief`, `persona`,
`goal`, `hidden_facts`, and `preference`, and expects the final ledger rows in
`expected.ledger`. `reference_script` is one correct path through the
conversation; the simulated customer may take a different one.

## Label status

* **CP1** expectations follow from how each message was written. A person
  should still read through the messages and their expected extractions.
* **CP2 and conversation** expectations come from the policy engine and are
  **provisional**. They become reference labels after a model that reads only
  `raw_data/guidelines.json` and `true_facts` gives its own decision and a
  person settles every disagreement (see `docs/WORKFLOW.md`, Labels).

## Policy audit and reference labels

Two scripts call a model, so they run on a machine with OpenAI access. Use
a model **different from the agent's** (`gpt-5.4-mini`); the scripts refuse
the agent's model. Every request and answer is saved in `cache.jsonl`, so a
rerun gives the same outputs without calling the model again, and the
committed outputs can be checked against their prompts.

1. **Audit the policy.**

   ```powershell
   .\run_policy_audit.ps1 -Model <model>
   ```

   27 checks: each family rule against the source text it cites and its
   full source subflow; each family's rules together for source branches
   that no rule handles; each general rule for conflicts with the source.
   Read `policy_audit/<model>/report.md`, write the team's decision for
   each issue in `review.csv`, and edit
   `processed_data/policy/policy_v1.json` where you agree. Then run
   `python scripts/render_policy_doc.py` and
   `python -m evaluation.build_cases`, and fix any agent unit tests the
   policy change affects.

2. **Label the cases from the guidelines alone.**

   ```powershell
   .\run_label_cases.ps1 -Model <model>                  # CP2 and conversations
   .\run_label_cases.ps1 -Model <model> -Layers cp1      # optional second reading of CP1
   ```

   The model sees the source subflow, the case's true facts, and the
   conversation before the agent's reply, never `policy_v1.json` or the
   engine's answer. It answers in a fixed vocabulary (offer these actions /
   decline / hand off / ask the customer first; what the customer's message
   means; each request's final outcome), and the script compares that with
   the engine-derived expectation. `labels/<model>/review.csv` lists the
   disagreements first. A run with other layers writes its own files
   (`--layers cp1` gives `labels-cp1.jsonl` and `review-cp1.csv`), and a
   rerun keeps the reviewer's decisions for rows whose labels did not change.

3. **Review.** In `review.csv`, fill `final` for every row where
   `agree` is `no`: `engine`, `model`, or `custom` (with the label as JSON in
   `final_custom`), and add a `reviewer_note`. Rows that agree are
   pre-filled with `engine`; spot-check some of them.

4. **Write the reference labels.**

   ```powershell
   .\.venv\Scripts\python -m evaluation.label_cases --apply-review evaluation\labels\<model>\review.csv
   ```

   This writes `labels/reference_labels.jsonl` (each label with who decided
   it) and `reference_labels.source.json` (the hash of each review sheet).
   Apply each sheet (`review.csv`, `review-cp1.csv`); labels from other
   sheets are kept.
   Commit the `policy_audit/` and `labels/` folders, including the caches.

If the policy changes after labeling, rerun step 2: the model's answers come
from the cache, only the engine side is recomputed, and the review sheet
shows what changed.

## Commands

```powershell
python -m evaluation.build_cases        # rebuild the case files (deterministic)
python -m unittest -q evaluation.test_cases evaluation.test_labeling evaluation.test_scoring evaluation.test_conversation evaluation.test_heldout
```

### Run and score the current model

Install the optional `llm` dependency, set `OPENAI_API_KEY`, and run from the
repository root. The default model is `gpt-5.4-mini`; `--model` selects another
interpreter model.

```powershell
python -m evaluation.run_model --model gpt-5.4-mini --case-id cp1-opening-01
python -m evaluation.run_model --model gpt-5.4-mini --layers cp1,cp2
```

The first command is a one-case trial; the second runs all 100 checkpoint
cases. `--limit N` takes the first N selected cases. `--output PATH` selects
a new output directory; otherwise each run gets a timestamped directory
under ignored `outputs/evaluation/`. It contains `run.json` (model, commit,
input hashes), `results.jsonl` (raw graph events), `scores.jsonl` (each
check's expected/actual values), `summary.json`, and `report.md`. One failed
case does not stop the rest; run errors are listed separately. A score
failure is reported, not treated as a command failure.

The runner replays each case prefix with scripted extraction and calls the
real model only for the case message. The scorer uses reviewed labels for
CP1 extraction, CP2 customer reading, and policy outcome; saved case
expectations check next steps, exact options/payloads, and ledger rows. It
accepts the reviewed refusal/withdrawal equivalence and compares item names
through the synthetic order's item index. Reference labels never enter the
model prompt. `unconfirmed_actions` is reported separately and must be zero.

### Run and score full conversations

The 20 conversation cases use a deterministic customer simulator. It sends the
case's opening message to the real interpreter, then answers the graph's
current `pending_question` from the case persona, goal, hidden facts, and
preference. Every customer turn is interpreted by the model. The simulator
stops at the case's `max_turns` limit or when it cannot answer the question;
both are scored as incomplete. The `reference_script` supplies the opening
customer message and, for older two-request cases, an item named in that
opening. Its scripted extractions and later turns are not replayed.

```powershell
python -m evaluation.run_conversations --model gpt-5.4-mini --case-id conversation-01
python -m evaluation.run_conversations --model gpt-5.4-mini
```

`--limit N` runs the first N cases. The output uses the same five files as the
checkpoint runner in a timestamped `outputs/evaluation/*-conversations/`
directory. The scorer compares final request outcomes with the reviewed
conversation labels, policy rule IDs with the saved case expectations, and
checks that each simulated action follows an explicit affirmative customer
turn for the same request. Read `results.jsonl` for full transcripts and graph
events when a case fails. This simulator covers the scripted customer goals;
it does not measure how naturally a human would respond to arbitrary wording.

To re-score saved full-conversation transcripts after a scorer change without
calling the model:

```bash
python -m evaluation.rescore_conversations PATH_TO_RUN --output PATH_TO_NEW_DIRECTORY
```

The command checks the case and label hashes against the original run and
writes corrected `scores.jsonl`, `summary.json`, `report.md`, and provenance
`run.json`; it does not replace the original files.

`evaluation.test_labeling` runs the audit and labeling scripts offline with a
stand-in model: prompts never show the project policy, comparisons and the
review sheet work, and reruns are served from the cache.

`evaluation.test_cases` replays every case with its expected extraction. If a
change to the graph or to `policy_v1.json` makes it fail, the saved
expectations are out of date: rebuild, check the diff, and relabel what
changed.

## Frozen held-out conversations

`evaluation/heldout/` holds 30 full-conversation cases that share no order,
customer, or opening phrasing with the development cases. They are frozen by
hash, labeled with `label_cases --layers heldout`, and used by `run_conversations --heldout` for A and
`run_prompt_baseline --heldout` for B. Completed runs append to `runs.jsonl`. See
[`heldout/README.md`](heldout/README.md).

## Policy decision ablation

The first A held-out run is archived at `evaluation/runs/20261129T005342Z-gpt-5.4-mini-heldout/` (30/30). Its common A/B score is saved in `rescore-ab/` beside that run; the rescore makes no model calls. B replaces the deterministic policy decision and the second policy gate check with a guideline-prompted model while retaining the policy file's fact structure. See [`BENCHMARK_ABLATION.md`](BENCHMARK_ABLATION.md) for commands, operation scoring, and provenance.

