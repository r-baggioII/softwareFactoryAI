# 3. Models are tiers: Gemini's free tier now, local models later

Date: 2026-12-16 · Status: accepted

## Context

The owner has a Gemini key on the AI Studio free tier, with little quota, and plans to move
the agents to local models. The spec (§2) lists self-hosting models as a non-goal; the
owner's decision takes precedence.

## Decision

- Code asks LiteLLM for a tier, never for a provider's model:

  | Tier | Today |
  | --- | --- |
  | `small` | `gemini-3.5-flash-lite` |
  | `medium` | `gemini-3.8-flash` |
  | `frontier` | `gemini-4-hydrogen` |
  | `classifier` | Qwen3.5-2B on this machine ([ADR 4](0004-local-classifier-model.md)) |

- All three Gemini models have a free tier. Gemini 4 Carbon and Neon do not.
- To protect the quota, LiteLLM allows 5, 3 and 2 requests per minute and never retries.
  These limits are deliberately low guesses: the real ones are shown in AI Studio.
- Automated tests never call Gemini.

## Consequences

- Moving a tier to a local model means editing `platform/litellm/config.yaml` only.
- LiteLLM reports what each call would cost at paid prices, so budgets can be tested even
  though nothing is charged.
- **Google may use free tier content to improve its products.** That is acceptable for
  whiteboard, which is public. It is not acceptable for a real client's code.
- An agent makes many calls per task, so the daily quota may allow only a few M1 runs a day.
- This laptop has no usable GPU. A local model able to do the Developer Agent's work needs
  other hardware.
