# 11. Each repository declares its test command and a JUnit XML report

Date: 2026-12-20 · Status: accepted

## Context

The Developer Agent and the evals read test results the same way: they run Playwright with
`--reporter=json` and walk its JSON report. That ties the factory to apps tested in a browser
with Playwright, while the spec (§1) aims at any client repository: a Python service tested
with pytest, a Java one with Maven, a CLI with Go's tests.

`repositories.test_command` already exists, but the runner appended Playwright flags to it and
knew where Playwright wrote its report. Two places could hold the rest of a repository's test
setup: the `repositories` table, or a config file in the repository (say `.sfai.yaml`).

## Decision

**The `repositories` table holds it.** Each row has `test_command` (a shell command run from
the repository root) and a new `test_report`: the path, relative to that root, where the
command leaves a **JUnit XML** report. The two travel together as `TestConfig` in
`packages/schemas`. The eval datasets declare the same pair in `dataset.yaml` (`tests:`).

Why the table and not a file in the repository:

- **The agent must not choose how it is judged.** The agent can edit any file in the
  repository. With the command in the repository, a change could turn it into `true` or point
  it at a report the change itself writes. The Git proxy could block the file, but a value the
  sandbox never sees needs no rule.
- No change to the client's repository is needed to onboard it, and the value is tenant
  scoped like everything else in the table.
- A file in the repository can come later as a default that an operator copies into the table.

Why JUnit XML: pytest, Maven, Gradle, Go (`gotestsum`), Jest, Vitest and Playwright all write
it, so one parser covers them. The runner (`sfai_developer.testing.run_tests`) deletes the
old report, runs the command, reads the report and builds the `TestSummary`:

- each `<testcase>` is one test, named `classname › name` (just `name` when the name already
  starts with the class, or there is no class);
- a test with `<skipped>` is left out; one with `<failure>` or `<error>` failed; a name seen
  twice passes only if every run passed;
- no report, an unreadable report or a report with no tests counts as one failure, as before;
- the report is untrusted (the code under test runs in the sandbox): a document with a DTD is
  refused, so no entity can expand, and at most 5 MB is read.

The command's exit code is not used: the report says which tests failed, and the PR lists them.

**The base branch's suite runs as it is.** Each repository also lists its tests in
`test_paths` (files or folders; `TestConfig.paths`). An agent may add files there, but not
change or delete the base branch's: before the tests run, the runner puts back every file
under those paths that differs from the base commit (`git diff --diff-filter=MDT`, then
`git checkout <base> -- …`). New files stay and run with the rest. The base is the commit the
Git proxy registered for the run (`base_sha`), even when the run's branch carries an earlier
iteration's work. The restored files are recorded on the attempt (`restored_tests`), shown in
the PR, and the prompt tells the agent the rule. Restoring rather than failing the run keeps
the agent's useful work, and the change that reaches the PR is the one that was tested. The
evals score the same way: they restore `tests.paths` before adding the hidden tests.

For whiteabord the command is

```
PLAYWRIGHT_JUNIT_OUTPUT_NAME=test-results/junit.xml npx playwright test --reporter=list,junit --retries=0 --workers=2
```

with the report at `test-results/junit.xml` (ignored by the repository's `.gitignore`), and
`tests` and `playwright.config.mjs` as its test paths (the config holds the retries and the
web server, so it is part of how the suite judges).
Playwright's JUnit names (`file › describe › title`) are the names its JSON report gave, so
`expected.json` of `whiteboard-v1` stays valid.

## Consequences

- The Developer and the evals have one runner and no Playwright code. The flags that used to
  be hard-coded (`--retries=0`, the number of workers) are now part of each repository's
  command. The evals run with 2 workers, as the Developer does, instead of 3.
- Migration 0004 adds `test_report` and moves rows still on the old default
  (`npx playwright test`) to the whiteabord command above. Other rows get
  `test-results/junit.xml`: if their command writes no report there, their runs end with "no
  report" until an operator sets both values.
- The runner keeps the report out of the commit (`.git/info/exclude`), whatever the
  repository's `.gitignore` says.
- A repository needs a sandbox image with its toolchain. The whiteabord image is still the
  only one (`SFAI_SANDBOX_IMAGE`); a per-repository image is not part of this decision.
- The prompt names the command but no framework or test folder: the agent is told to follow
  the layout of the repository's existing tests.
- Lint and type checks (spec §7.5) can be added the same way later, as more commands per
  repository.
