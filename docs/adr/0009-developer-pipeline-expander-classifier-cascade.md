# 9. The Developer pipeline: Expander, Classifier, cascade, and how it is measured

Date: 2026-12-18 · Status: accepted

## Context

M2 (spec §19) adds the steps in front of and around the executor of ADR 8: an Expander
that finds the code to read (§7.5 step 2), a Classifier that picks the model tier and the
autonomy (step 3), and a cascade to the next tier when the tests fail (step 6). It also asks
for evals of each part and a comparison of the pipeline with plain OpenCode.

## Decision

**Code index.** A repository is indexed once per commit and tenant (`code_snapshots`,
`code_chunks`). tree-sitter splits JavaScript and Python into functions, methods and classes;
a function over 80 lines is split into its inner functions and blocks, and short neighbours
are merged. Other files are split into blocks of 50 lines. Vectors live in pgvector
(`chunk_embeddings`), keyed by tenant, model and the hash of the chunk's text, so a new
commit embeds only what changed and vectors of two models are never compared. Every query
filters by `tenant_id`.

**Embeddings.** Qwen3-Embedding-0.6B (Q8_0, 639 MB, Apache-2.0) on llama.cpp, behind LiteLLM
as the `embedding` tier: local, free, multilingual (the Specs are in Spanish) and trained on
code. 4 threads, 1 GB. It embeds about 150–200 tokens a second on this laptop: the first
index of whiteabord (516 chunks) takes about 30 minutes; a task's new commit takes seconds.

**Retrieval.** Three rankings of files, merged by reciprocal rank fusion:

- semantic: the Spec against the chunks (pgvector, cosine);
- text: quoted phrases, CSS selectors, identifiers and words of the Spec found in files,
  accents ignored, weighted by rarity. The spec names ripgrep; the host has none and the
  repositories are small, so this is a Python scan of `git ls-files`. The `code-search` MCP
  server of M3 runs where ripgrep is installed;
- symbol: identifiers in the Spec that name a function, class or method.

The context pack holds the top 6 files and their best chunks within 6,000 tokens. In the
prompt it is fenced as repository excerpts, which are untrusted like the Spec.

**Classifier.** The `classifier` tier (local Qwen3.5-2B, ADR 4; Groq when it is off) returns
`{complexity, risk, rationale}` under a JSON schema. Deterministic rules then raise the risk
when the Spec mentions, or the context pack points at, sign-in and sessions, access control,
security, payments, the data model, or CI, infrastructure, dependencies and secrets. Words
match whole (with explicit prefixes such as `contrasen*`), in Spanish and English, so that
`tablero` is not `table`. Rules never lower a risk. Complexity S, M, L maps to `small`,
`medium`, `frontier`; high risk means human review. If the model fails, the answer is M and
the rules' risk.

**Cascade.** Only when the tests fail, only once, only to the next tier (`small` → `medium` →
`frontier`), and only while the run's key has budget left. The working tree is reset, a new
OpenCode session starts on the next tier, and its prompt lists the tests that failed. The
run's LiteLLM key allows exactly the tiers of the plan.

**Eval runs.** The Developer can start from a local repository (sent into the sandbox as a
`git bundle`) and return the change as a patch; nothing goes through the Git proxy. A task is
resolved when its hidden fail-to-pass tests and all pass-to-pass tests pass, after the
repo's own test files are restored, so an agent cannot pass by weakening them. Baseline =
the same Developer with no Expander, no Classifier and no cascade.

**Where evals run.** The Expander and Classifier evals use only local models; they run in CI
(job `evals`) with gates: recall@3 ≥ 0.75 and high-risk recall = 1. The vectors are cached
between CI runs. The Developer eval calls paid coding models: it runs by hand, behind
`--allow-model-calls`.

## Results (2026-12-18)

Expander, 24 tasks of `whiteboard-v1` (`evals/reports/expander-whiteboard-v1.md`):

| Retriever | R@1 | R@3 | R@5 |
| --- | --- | --- | --- |
| fused | 0.60 | 0.83 | 0.92 |
| semantic | 0.31 | 0.88 | 0.92 |
| text | 0.48 | 0.75 | 0.92 |
| symbol | 0.00 | 0.00 | 0.00 |

Fusion doubles recall@1 and costs a little at k=3. The symbol retriever finds nothing here:
clients do not name functions. The misses rank generic files first (`index.html`, the
README); a lower weight for documentation is the first thing to try, on a larger dataset
than the one it would be tuned on.

Classifier, same tasks (`evals/reports/classifier-whiteboard-v1.md`): complexity accuracy
0.88, risk accuracy 0.92, high-risk recall 1.00 (4 of 4), under-estimation 0, cost 90 %
below sending everything to `frontier`. The model alone gets risk right in 0.83: the rules
add the rest, and also flag two low-risk tasks (sign-up with a password; boards shared with
me), which only costs a human review.

Developer, baseline vs. pipeline, 24 tasks each (`evals/reports/developer-whiteboard-v1.md`).
Both modes ran on one model, the owner's Qwen4 on their GPU, as `small`, with the pipeline
capped at `small`. So the Classifier's routing and the cascade did not run; what differs is
the Expander's context in the prompt.

| Mode | Resolved | Mean / median time | Input tokens, mean / median | Output tokens, mean |
| --- | --- | --- | --- | --- |
| baseline | 24 / 24 | 340 s / 239 s | 27,305 / 22,174 | 10,075 |
| pipeline | 24 / 24 | 335 s / 297 s | 24,609 / 19,703 | 10,114 |

Both modes resolve every task, so this dataset cannot tell them apart on resolve rate.
The context cuts input tokens by about 10 % (7 % of all tokens) but not time; per task, the
pipeline was faster on 11 of 24 and used fewer input tokens on 12 of 24. Run-to-run
variance is large: single tasks swing 3–5x either way, so one run per task is too little
to read anything finer. Cost is $0 in both modes: the model is free.

Two harness faults hit the first pass and were rerun with `--task`: a hung OpenCode health
probe that used the whole wait (fixed), and the remote model server going down mid-run.

## Consequences

- The M2 "done when" is met as a measurement, not as a win: on this dataset the pipeline
  is no better than plain OpenCode. Its worth has to be shown on harder tasks, on a
  weaker `small` model, or with the cascade allowed to climb.
- The labels are mine and the dataset is small and lopsided (22 of 24 tasks are S). The
  Classifier numbers say it does not under-estimate here; they do not say much about M and L.
- Indexing is the slow step. A larger repository needs a faster embedding setup (more
  threads, a GPU, or a provider), or indexing on push instead of on the first run.
