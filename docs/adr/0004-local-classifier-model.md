# 4. Qwen3.5-2B as the local classifier model

Date: 2026-12-16 · Status: accepted, to be confirmed by M2 evals

## Context

The classifier should run on the development laptop (6 cores, 15 GB of RAM, no usable GPU)
without overloading it. It only has to return a small JSON object.

## Decision

- Model: Qwen3.5-2B, Q4_K_M quantization. 1.28 GB, Apache-2.0.
- Runtime: the llama.cpp server, which has an OpenAI-compatible API, behind LiteLLM as
  `classifier`. Thinking is off and the output is constrained by a JSON schema.
- Limits: 4 threads, 2.5 GB of memory, one request at a time. It is an opt-in Compose
  profile, so it uses nothing unless started with `make classifier-up`.

## Evidence

Eight hand-written requests on 2026-12-16. This is a smoke test, not an eval:

- every answer was valid JSON
- 4 to 8 seconds per request
- complexity right in 5 of 8, risk right in 7 of 8

The risk mistake was store credit used at checkout, rated `low`. That is the dangerous kind.

## Consequences

- The spec's deterministic risk rules (§7.5) are required, not optional: the model alone
  must never be able to lower a risk.
- M2 measures this on the dataset. If it falls short, the next steps are a better prompt with
  examples, then Qwen3.5-4B (2.74 GB, slower).
