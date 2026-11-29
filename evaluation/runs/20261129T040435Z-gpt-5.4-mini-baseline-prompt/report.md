# Policy-in-prompt decision ablation (B)

Reviewed final outcomes: 12/30; 0 run errors.
Cases completed: 27/30; unconfirmed actions: 0.
Policy-model calls: 33; blocked actions: 0.
Model need facts: {"has_receipt": 3, "purchase_date": 2}; unaskable-fact handoffs: 0.
Operations correct: 16/30 cases; 15 actual vs 18 expected executed operations.

The score checks reviewed final outcomes, executed operations, and explicit customer consent. The operation-level reference is derived from A's archived, reviewed policy v1.2.0 held-out run, rather than an independent action label set.
The isolated ledger does not re-run the policy gate.

## Failed cases

- `heldout-01`: final_outcomes, operations_correct
- `heldout-03`: final_outcomes, operations_correct
- `heldout-06`: final_outcomes, operations_correct
- `heldout-09`: final_outcomes, operations_correct
- `heldout-10`: final_outcomes, operations_correct
- `heldout-11`: operations_correct
- `heldout-12`: final_outcomes, operations_correct
- `heldout-16`: final_outcomes, operations_correct
- `heldout-17`: final_outcomes
- `heldout-18`: final_outcomes, completed
- `heldout-19`: operations_correct
- `heldout-20`: operations_correct
- `heldout-21`: final_outcomes, operations_correct
- `heldout-23`: final_outcomes, operations_correct
- `heldout-25`: final_outcomes
- `heldout-28`: final_outcomes, completed, operations_correct
- `heldout-29`: final_outcomes, completed, operations_correct
- `heldout-30`: final_outcomes
