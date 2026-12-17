# 6. How the eval dataset is built

Date: 2026-12-17 · Status: accepted (replaces the Medusa version of 2026-12-16)

## Context

The spec (§15) asks for 20 to 30 closed issues with a base commit, a Spec, a test command and
the hidden tests of the real fix. The target app (ADR 7) has no issue history.

## Decision

- **Tasks are synthetic.** Each one starts from a real commit, and its `setup` edits break
  something (a bug) or take a feature out. The untouched commit is the reference solution.
  This is the injected-bug method the spec already plans for the QA Agent's eval.
- One folder per task in `evals/datasets/whiteboard-v1/tasks`: `task.yaml` (setup, Spec,
  labels, relevant files) and the hidden tests. `dataset.yaml` names the repo and the image.
- A task counts only if `make dataset-check` proves it in the sandbox: the hidden tests pass at
  the base commit, at least one fails after setup, and the repo's own tests still pass after
  setup, so the problem can only be found from the Spec. `expected.json` records the result.
- **Agents never see the setup.** The runner exports the commit without history, applies the
  setup and makes a single new commit, so `git log` shows nothing.
- Specs are in Spanish, like the app. They describe what is seen and what is expected, never the
  cause or a file. Features name the element ids or texts the tests look for, as a client's
  design would.
- Labels: `S` is one small spot, `M` is several places. Risk is `high` for authentication,
  permissions and injection.

## Consequences

- 24 tasks: 20 bugs and 4 features, in the editor, the board list, sharing and accounts.
- Synthetic bugs are cleaner than real ones: one cause, one place. Resolve rates will be higher
  than on real issues, so compare pipelines with each other, not with published benchmarks.
- No `L` tasks: large features rarely come with one clean hidden test.
- Hidden tests use the app's globals. A correct fix that renames them would fail.
- Specs, labels and tests were written by Claude. A person should review them.
