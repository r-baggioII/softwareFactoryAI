# 10. Model tiers: Gemini, the owner's GPU and NVIDIA NIM, each with a backup

Date: 2026-12-18 · Status: accepted (supersedes the tier list of ADR 3)

## Context

The Gemini free tier is too small for a coding agent: a run makes 100–150 calls of 15–20k
tokens, and in M1 one run ended on a provider 503 and another on our own rate limits (ADR 8).
Since then the owner made two more sources available: Qwen4-35B-A3B on their own GPU machine
(llama.cpp, 131k context, 4 slots, reached over ZeroTier) and an NVIDIA NIM key, whose free
tier serves larger models. The factory runs one Developer Agent at a time for one client, so
a single free key per provider is enough.

## Decision

Each coding tier is one LiteLLM model group with two deployments. The first (`order: 1`)
serves while it is within its `rpm`/`tpm` and healthy; the second (`order: 2`) takes over
when it is not. One router retry (`num_retries: 1`, failed deployments cool down 60 s) lets a
503 or a 429 land on the backup instead of ending the run.

| Tier | First | Backup |
| --- | --- | --- |
| `small` | Gemini 3.5 Flash Lite (AI Studio free tier) | Nemotron 3.5 Super 120B-A12B (NIM) |
| `medium` | Qwen4-35B-A3B on the owner's GPU | the same model on NIM |
| `frontier` | Kimi K3.1 Pro (NIM) | Nemotron 3 Ultra 550B-A55B (NIM) |

`classifier` (local Qwen3.5-2B, Groq as fallback) and `embedding` (local) do not change.

Models were picked on 2026-12-18 by one request each that had to call a tool, as OpenCode
does: all six answered with the tool call. On NIM the free tier is uneven: Kimi first
answered "overloaded", Nemotron Ultra and GLM 5.3 Flash did not answer within two minutes,
then Kimi and Nemotron Ultra answered in about 18 s; Qwen4 and Nemotron Super in under 2 s.
GLM was left out.

NIM models go through LiteLLM's generic OpenAI-compatible client (`openai/<model>` with
NIM's base URL), so tool definitions pass through untouched. Their price is set to 0: the
free tier costs nothing, and budgets in LiteLLM therefore only bind Gemini.

Applied and checked on 2026-12-18, one short request per tier: `small` was served by
Gemini (3 s), `medium` by the owner's GPU (0.8 s), `frontier` by Kimi (21 s). Five
`small` requests in a row: the router sent the third request of that minute and every later
one to Nemotron Super, with no 429 from Gemini, and went back to Gemini a minute later. So
Gemini takes about 2 requests a minute here, not the 5 set as `rpm`: the router seems to
count each call more than once. Raising Gemini's `rpm` would use more of its free quota;
it was left as is.

## Consequences

- A request to `small` may be served by either model, and an OpenCode session may switch
  between them mid-run. The cascade `small` → `medium` still changes model family.
- Costs in `agent_runs` and in the evals undercount: free models count as 0. Tokens are the
  comparable measure across tiers; the eval reports show them.
- The NIM free tier has no published quota per model; `rpm` values here are guesses kept low.
  Running more than one Developer at a time would need a quota check first.
- The `medium` tier depends on a machine outside the stack. When it is off, NIM serves the
  same model, slower.
