# Retail agent checkpoint evaluation

Cases: 98 scored; 91 passed; 2 run errors.
Unconfirmed actions: 0.

## By layer

| Layer | Passed | Total |
| --- | ---: | ---: |
| cp1 | 53 | 59 |
| cp2 | 38 | 39 |

## Failed cases

- `cp1-order_id-02`: extraction, next_steps, decision_details
- `cp1-order_id-05`: extraction, next_steps, decision_details
- `cp1-item-03`: extraction, next_steps, decision_details
- `cp1-coupon_code-02`: next_steps
- `cp1-coupon_code-04`: next_steps, decision_details, ledger
- `cp1-correction-03`: extraction, next_steps, decision_details, ledger
- `cp2-consent-09`: decision_details, ledger
- `cp1-opening-08`: run error (ValidationError: 2 validation errors for TurnExtraction
identity
  Input should be a valid dictionary or instance of Identity [type=model_type, input_value=None, input_type=NoneType]
    For further information visit https://errors.pydantic.dev/2.14/v/model_type
customer_facts
  Input should be a valid dictionary or instance of CustomerFacts [type=model_type, input_value=None, input_type=NoneType]
    For further information visit https://errors.pydantic.dev/2.14/v/model_type)
- `cp2-policy_decision-03`: run error (ValidationError: 2 validation errors for TurnExtraction
identity
  Input should be a valid dictionary or instance of Identity [type=model_type, input_value=None, input_type=NoneType]
    For further information visit https://errors.pydantic.dev/2.14/v/model_type
customer_facts
  Input should be a valid dictionary or instance of CustomerFacts [type=model_type, input_value=None, input_type=NoneType]
    For further information visit https://errors.pydantic.dev/2.14/v/model_type)
