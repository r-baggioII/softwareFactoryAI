# 15. The QA Agent

Date: 2026-12-20 · Status: accepted (M3 slice 4 of ADR 12)

## Context

Spec §7.6: a QA Agent in its own sandbox judges the Developer's branch against the Spec. It
gets only the Spec, the branch and the preview, never the Developer's reasoning; it writes
tests from the acceptance criteria, runs them with the repository's suite, checks the
preview with Playwright MCP, and returns `{verdict, criteria, failures, artifacts}`. M3's
"done when" wants it to catch injected bugs. The owner decided: QA asks LiteLLM for the
same tiers as the Developer (no new models), and it never runs at the same time as a
Developer run.

## Decision

- **`agents/qa` (`sfai-qa`)** reuses the Developer's sandbox, OpenCode driver, per-run keys,
  Git proxy client and test runner. Its sandbox also joins the internal preview network.
- **The browser**: `@playwright/mcp` 0.0.87 (built on Playwright 1.66, like the image) is in
  the sandbox image and is OpenCode's MCP server, headless, with `--allowed-origins` set to
  the preview's origin. The sandbox has no internet anyway; the flag keeps the browser on
  the preview.
- **The tier** is the one triage gave the Work Item (S small, M medium, L frontier), with
  the Work Item's remaining budget; the run is booked in `agent_runs` as `qa`.
- **What QA may change**: new files under the repository's test paths. After the session
  the runner undoes QA's commits and every change outside those paths, puts back the
  existing tests, runs the whole suite, and pushes QA's new test files to `ai/<id>` through
  the Git proxy (spec §11: test files only, same branch).
- **The verdict is the runner's**, from the agent's JSON report and the suite: `pass` only
  if every acceptance criterion is reported `pass` and the suite is green. A criterion the
  agent did not report is `not_checked`, which fails. No usable report, a timeout or no
  budget is not a verdict: the workflow escalates to a person instead of sending the
  Developer a report nobody wrote.
- **The Developer protects QA's tests**: a run now restores test files as they were at the
  commit it starts from (the branch head on later iterations), not at the base branch, so
  it must make QA's tests pass rather than edit them. This refines ADR 11.
- **One sandbox at a time**: the worker's Developer and QA activities share one slot
  (`max_concurrent_runs`, 1), across all workflows.
- **In the workflow**: `qa` runs the `run_qa` activity on the preview's internal URL (20
  minutes, never retried). `WorkflowInput.qa = "human"` keeps the manual verdict
  (`sfai-orchestrator qa`) for demos without model calls.
- **Eval** (`make eval-qa`, real models, ask first): for each task, QA must fail the
  starting tree (the injected bug) and pass the reference solution. It never sees the
  hidden tests or the setup. Reported: bugs caught, false alarms, runs without a verdict.

## Consequences

- QA's tests stay in the PR, so the reviewer sees how the criteria were checked.
- A QA that writes a wrong test fails a correct branch; the false-alarm rate measures that,
  and the Developer then gets a report it cannot satisfy: the iteration cap escalates it.
- QA cannot see the Developer's summary, so it cannot be talked into a pass by it.

## First eval runs (2026-12-20, Qwen4 as `medium`, owner's OK)

| Task | Buggy tree | Fixed tree |
| --- | --- | --- |
| wb-001 (palette never uses its 8th color) | fail, caught: "`colorFor` indexes with `length - 1`" | pass |
| wb-002 (blank names not replaced by the email prefix) | fail, caught: "`displayName` must trim and fall back" | pass |

4 of 4 right, no runs without a verdict, 2–9 minutes a run, ~35k input tokens, $0 (the
owner's GPU). Each run added one test file. Two tasks are a smoke test, not a measure: the
rest of the dataset is still to run (`make eval-qa`, report in `evals/reports/qa-*.md`).
