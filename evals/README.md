# Evals

`datasets/whiteboard-v1` holds 24 tasks for [whiteboard](https://github.com/r-baggioII/whiteabord):
20 bugs and 4 small features, each with a Spec written the way a client would ask for it. M2 uses
them to measure the Developer Agent: give it the Spec and the starting code, then run the hidden
tests.

The app has no issue history, so the tasks are synthetic: each one takes a real commit and breaks
something or takes a feature out. [ADR 6](../docs/adr/0006-eval-dataset.md) explains why and the
limits that come with it.

## A task

`tasks/<id>/task.yaml`:

| Field | Meaning |
| --- | --- |
| `spec` | What the agent receives |
| `base_commit` | The real commit. It is also the reference solution. |
| `setup` | Edits that make the starting point. Never show them to an agent. |
| `hidden_tests` | Files next to `task.yaml`. Never show them to an agent. |
| `relevant_files` | Files the solution changes, to measure the Expander's recall |
| `labels` | Expected classification |

`dataset.yaml` names the repo and the sandbox image. `expected.json` lists, for each task, the
tests that must change from failing to passing and the ones that must keep passing.

The starting point an agent sees is the commit's files with the setup applied, in a new repo with
a single commit, so the history does not reveal the answer (`sfai_evals.workspace.starting_tree`).

## Check the dataset

This proves that each task fails after setup and passes at the base commit. It runs the tests in
the sandbox image with no network; the whole dataset takes about 5 minutes.

```bash
make sandbox-image
make dataset-check                        # everything
make dataset-check ARGS="--only wb-004"   # one task
```

The clone is in `.work/targets/`, the trees and logs in `.work/validate/whiteboard-v1/`.

## Run the evals

| Command | Measures | Models | Cost |
| --- | --- | --- | --- |
| `make evals` | Expander recall@k, Classifier accuracy | local (`make classifier-up`) | free; also in CI |
| `make eval-developer ARGS="--allow-model-calls"` | Resolve rate, cost and time, baseline vs. pipeline | the coding tiers | paid: ask first |

Reports go to `reports/` (Markdown and JSON). The first `make evals` indexes the repo and takes
about 30 minutes; later runs reuse the vectors. Useful arguments:

```bash
make evals ARGS="--task wb-021"                                     # one task
make eval-developer ARGS="--allow-model-calls --mode pipeline --task wb-001 --task wb-004"
make eval-developer ARGS="--report-only"                            # rebuild the report
```

The Developer eval never pushes: the agent starts from the task's starting tree, its change
comes back as a patch, and the patch is scored on a fresh copy with the repo's test files
restored and the hidden tests added. [ADR 9](../docs/adr/0009-developer-pipeline-expander-classifier-cascade.md)
has the method and the latest results.

## Add a task

1. Pick something a client could notice. Write the `setup` edit that breaks it or takes it out;
   each `old` text must occur exactly once in its file.
2. Write the Spec: what is seen and what is expected, not the cause. For a feature, name the ids
   or texts the tests look for.
3. Write `hidden.spec.mjs`. It runs next to the repo's tests and can import `./helpers.mjs`.
4. Run `make dataset-check ARGS="--only <id>"`.
