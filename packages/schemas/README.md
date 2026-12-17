# Schemas

The data contracts every service shares: `Spec`, `WorkItem`, `Classification` and
`AuditEvent`. The Pydantic models are the source of truth. `schema.json` and `ts/index.ts` are
generated from them; never edit those two by hand.

To change a contract:

1. Edit the model in `src/sfai_schemas`.
2. Run `make schemas` in the repository root and commit the generated files. CI fails if they
   are out of date.
3. Update the services that use it.

Rules beyond the field types:

- A Spec has at least one acceptance criterion, with unique ids `AC1`, `AC2` and so on.
- A bug needs reproduction steps.
- Creating a Work Item never accepts a tenant, an author, a state or a budget. The server
  sets them.

Amounts of money travel as strings in JSON, so they keep their exact value.
