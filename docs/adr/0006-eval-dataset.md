# 6. How the eval dataset is built

Date: 2026-12-16 · Status: accepted

## Context

The spec (§15) asks for 20 to 30 closed issues with a base commit, a Spec, a test command and
the hidden tests of the real fix.

## Decision

- One YAML file per task in `evals/datasets/medusa-v1`. Hidden tests are not copied: the file
  names them and the runner takes them from the fix commit.
- A task counts only if `make dataset-check` proves it in a container: with the hidden tests
  added, the base commit fails, and the real fix passes. `expected.json` records which tests
  change from failing to passing.
- Specs are written in a client's words. They describe what is seen and what is expected, and
  never the cause, a file or the fix. A test enforces part of this.
- Tasks whose hidden tests import a file created by the fix were rejected, because no agent
  could pass them from the Spec.
- Labels: `S` is one small spot, `M` is new logic or several files. Risk is `high` for
  payments, prices charged, refunds and authentication.

## Consequences

- Agents must work on a clone without the fix commit. The fork's history contains every
  solution, so the M1 runner must not give agents access to it.
- The dataset has no `L` tasks. Large features rarely come with one clean hidden test, so
  they need another kind of eval.
- These fixes are public and from late 2026. A model trained later may have seen them.
- Specs and labels were written by Claude from the issue text. A person should review them.
