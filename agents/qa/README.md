# QA Agent

Judges an agent branch against its Spec (spec §7.6, ADR 15). It gets the Spec, the branch
and the preview's URL, never the Developer's reasoning.

1. Its own sandbox (the Developer's hardening) on the sandbox network and, with a preview,
   the internal preview network.
2. OpenCode writes tests for each acceptance criterion in new files under the repository's
   test paths, runs the suite, and checks the preview in a headless browser (Playwright MCP,
   limited to the preview's origin). It ends with a JSON report.
3. The runner undoes everything but QA's new test files, restores the existing tests, runs
   the whole suite, and decides: `pass` only if every criterion was seen to pass and the
   suite is green.
4. QA's new tests are pushed to `ai/<id>` through the Git proxy.

| Module | Role |
| --- | --- |
| `run.py` | The run, the cleanup of QA's changes, the push |
| `prompt.py` | The task text |
| `report.py` | The agent's report and the verdict |
| `service.py` | Booking a run and recording it (used by the Orchestrator) |
| `agent_server.py` | The A2A server (`make qa-agent`, skill `judge`, port 18111; ADR 16) |

A booked run also gets the MCP servers `workitems` and `code-search` (ADR 17).

The Orchestrator calls it over A2A after the Developer, never at the same time; the eval
runs it in process. Tests use fakes:
`make test`. The eval (`make eval-qa`) calls real models: ask first.
