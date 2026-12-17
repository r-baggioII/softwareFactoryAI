# Evals

`datasets/medusa-v1` holds 34 real bugs and small changes from Medusa, each with a Spec written
the way a client would ask for it. M2 uses them to measure the Developer Agent: give it the Spec
and the code before the fix, then run the tests from the real fix.

## A task

| Field | Meaning |
| --- | --- |
| `spec` | What the agent receives |
| `base_commit` | The code the agent starts from |
| `hidden_tests` | Tests from the real fix. Never show them to an agent. |
| `fix_commit` | The real solution. Never show it either. |
| `relevant_files` | Files the real fix changed, to measure the Expander's recall |
| `labels` | Expected classification |

`expected.json` lists, for each task, the tests that must change from failing to passing and the
ones that must keep passing.

## Check the dataset

This proves that each task fails before the real fix and passes after it. It uses up to 8 CPUs and
7 GB of memory, so run `make down` first on a small machine.

```bash
git clone --shallow-since=2026-10-15 --single-branch -b develop \
  https://github.com/r-baggioII/medusa.git .work/medusa
docker build -t sfai/medusa-sandbox:dev platform/sandbox-images/medusa
make dataset-check                       # everything
make dataset-check ARGS="--only m18203"  # one task
```

`.work/medusa` is reset on every task: do not keep changes there. The log of each task is in
`.work/validate/<task>/log.txt`.

## Add a task

1. Find a merged pull request that closes an issue and adds tests, all in one package.
2. Write the YAML file. Describe what the client sees and expects, not the cause.
3. Run `make dataset-check ARGS="--update --only <id>"`.

[ADR 6](../docs/adr/0006-eval-dataset.md) explains the choices and the known limits.
