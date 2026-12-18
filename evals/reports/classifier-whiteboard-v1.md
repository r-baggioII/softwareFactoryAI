# Classifier on whiteboard-v1

Model: the `classifier` tier. Final answer: the model's, with risk raised by the deterministic rules.

| Metric | Value |
| --- | --- |
| tasks | 24 |
| model_answered | 1.00 |
| complexity_accuracy | 0.88 |
| risk_accuracy | 0.92 |
| model_risk_accuracy | 0.83 |
| high_risk_recall | 1.00 |
| under_estimation_rate | 0.00 |
| cost_saved_vs_frontier | 0.90 |

Complexity:

| label \ predicted | S | M | L |
|---|---|---|---|
| S | 19 | 3 | 0 |
| M | 0 | 2 | 0 |
| L | 0 | 0 | 0 |

Risk:

| label \ predicted | low | high |
|---|---|---|
| low | 18 | 2 |
| high | 0 | 4 |

| Task | Label | Model | Final | Rules |
| --- | --- | --- | --- | --- |
| wb-001 | S/low | S/low | S/low |  |
| wb-002 | S/low | S/low | S/high | auth |
| wb-003 | S/low | S/low | S/low |  |
| wb-004 | S/low | M/low | M/low |  |
| wb-005 | S/low | S/low | S/low |  |
| wb-006 | S/low | S/low | S/low |  |
| wb-007 | S/low | S/low | S/low |  |
| wb-008 | S/low | S/low | S/low |  |
| wb-009 | S/low | S/low | S/low |  |
| wb-010 | S/low | S/low | S/low |  |
| wb-011 | S/high | M/low | M/high | access control |
| wb-012 | S/low | S/low | S/low |  |
| wb-013 | S/low | S/low | S/low |  |
| wb-014 | S/low | S/low | S/low |  |
| wb-015 | S/high | S/low | S/high | auth, access control, security |
| wb-016 | S/high | S/low | S/high | auth |
| wb-017 | S/high | S/low | S/high | auth, access control |
| wb-018 | S/low | S/low | S/low |  |
| wb-019 | S/low | S/low | S/low |  |
| wb-020 | S/low | S/low | S/low |  |
| wb-021 | M/low | M/low | M/low |  |
| wb-022 | S/low | M/low | M/low |  |
| wb-023 | M/low | M/low | M/high | access control |
| wb-024 | S/low | S/low | S/low |  |
