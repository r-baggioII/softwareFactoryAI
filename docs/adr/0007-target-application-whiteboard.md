# 7. The client's software is whiteboard

Date: 2026-12-17 · Status: accepted · Supersedes [ADR 1](0001-target-application-medusa.md)

## Context

Medusa (ADR 1) had two problems. Parts of it are under a proprietary license, and building or
running the server pulls them in, which M3's preview environments need. It is also large: one
module's tests take minutes and gigabytes on this laptop. The project owner has their own app,
[r-baggioII/whiteabord](https://github.com/r-baggioII/whiteabord), and chose it instead.

## Decision

- The target is `r-baggioII/whiteabord`, used directly: it is the owner's repo, so no fork.
  It is a collaborative whiteboard: plain JavaScript in `web/` with no build step, a desktop
  version in Python, and Supabase or a local mode as backend.
- **Local mode is the test and preview setup.** With an empty `web/js/config.js` the app keeps
  accounts and boards in the browser, so a static file server is a complete preview with no
  secrets. Supabase and the Cloudflare channel stay out of sandboxes.
- The repo had no tests. We added a Playwright suite (34 tests: utilities, model, local backend
  and browser flows) and a GitHub Actions workflow, proposed in
  [whiteabord#1](https://github.com/r-baggioII/whiteabord/pull/1). It runs in 7 seconds.
- The sandbox image is the official Playwright image plus ripgrep and the test dependencies,
  so tests run with no network.
- The desktop version (PySide6) is out of scope for agents for now: Work Items target `web/`.

## Consequences

- Fast feedback: the whole suite runs in seconds, so the Developer Agent can run it after every
  change and the eval dataset validates in a few minutes.
- The repo has no closed issues, so the eval dataset is synthetic (ADR 6).
- Tests reach into the app through its globals and `window.WB`. Renaming those breaks tests,
  which agents must then update.
- Every eval task uses commit `c46c17e` from the PR branch. If that branch is deleted before
  it is merged, the commit must be fetched while it still exists, or the tasks re-pinned.
