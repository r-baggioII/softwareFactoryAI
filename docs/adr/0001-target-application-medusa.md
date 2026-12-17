# 1. Medusa is the client's software

Date: 2026-12-16 · Status: superseded by [ADR 7](0007-target-application-whiteboard.md)

## Context

The spec (§21) left the target app open. Every later milestone depends on it: the sandbox
image, the eval dataset, previews and demos. The owner chose
[Medusa](https://github.com/medusajs/medusa), an open source commerce platform.

## Decision

- The target is the public fork [`r-baggioII/medusa`](https://github.com/r-baggioII/medusa),
  default branch `develop`.
- **Enterprise code stays out.** Most of Medusa is MIT, but `packages/modules/rbac`,
  `packages/modules/audit` and `packages/modules/providers/auth-oidc` need a commercial
  agreement. Our scripts never build or run them, and no eval task touches them.
- Tests load modules through `@medusajs/medusa/<module>`. Building that package would also
  build the Enterprise ones, so `evals/runners/medusa/link-modules.sh` transpiles only the
  open source re-exports.

## Consequences

- There are over a thousand closed issues linked to pull requests, so the dataset can grow.
- The repository is large: the working copy with dependencies and builds takes about 2.4 GB,
  and a first build of the packages we need takes about a minute with 8 CPUs.
- The HTTP integration tests start the whole application, including the Enterprise packages,
  so they are not used. The same applies to running the full Medusa server, which **preview
  environments need in M3**. Before M3 we need one of: a Medusa version from before the
  Enterprise split, a build without those modules, or an agreement with Medusa.
- If a test cannot resolve a module, Medusa's runner can hang instead of failing. Every run
  needs a timeout.
