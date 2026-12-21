# Intake

Turns a conversation with a client into a confirmed Spec (ADR 19). One LiteLLM tier does
both steps (`SFAI_INTAKE_TIER`, `medium` by default).

1. **Conversation** (`conversation.py`): the agent asks, one question at a time, until it
   understands. Then it writes the request in one to three plain paragraphs. It never sees
   the Spec's schema.
2. **Spec writer** (`writer.py`): one structured-output call fills the Spec's fields from
   those paragraphs.
   - `description` is the paragraphs, word for word.
   - Criterion ids and `language` are set by the platform.
   - Checks are deterministic: the `Spec` schema plus a few limits (`check`).
   - The writer retries once with the problems. If it still fails, the agent asks the client
     for what is missing.
3. **Read-back** (`readback`): built from the Spec itself, the summary plus the criteria in
   plain words. The client's "yes" confirms exactly what is stored.

`engine.py` runs one turn (`talking` → `proposed` → `confirmed`). It has no database: the
API keeps the sessions (`/intake/sessions`) and, on "yes", creates and confirms the Work
Item in the session's trace.

```bash
make api        # the API, with the intake
make intake     # talk to it in the terminal (calls the model)
```

Tests use a scripted model: `make test`.
