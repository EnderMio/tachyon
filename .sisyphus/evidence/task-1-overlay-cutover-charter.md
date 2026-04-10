# Task 1 — Overlay Cutover Charter (Frozen)

## Execution Lane Freeze

- Branch name is fixed to `lt2/authoritative-overlay-cutover`.
- Annotated tag name is fixed to `lt2-cutover-base`.
- The `lt2-cutover-base` tag anchors the pre-cutover base commit and is created before the charter commit.
- No compatibility bridge wording is allowed in this cutover lane.

## Frozen Publish Vocabulary (Verbatim)

- `manifest generation publish`
- `published extent record`
- `durable manifest journal`
- `reserve-on-stage, validate-before-publish, reclaim-after-retire`
- `manifest-unreachable + reader-unpinned + recovery-safe`

## Frozen Ownership Boundaries

- `src/core/` owns ABI/event vocabulary.
- `src/worker/` owns publish/journal/budget/GC.
- `src/shim/` consumes manifest truth only.
- `tests/scripts/` keeps stable artifact names and `BLOCKED_ENV` semantics.

## Runtime Truth Contract After Cutover

- `base_object_ready`, `committed_parts[]`, and resident-page heuristics are no longer runtime truth after cutover.
- `src/shim/` is consumer-only and must not derive visibility truth from legacy `base_object_ready`, `committed_parts[]`, or resident-page heuristics.
- Runtime authority is the worker-published manifest model, with recovery rooted in the durable manifest journal contract.

## Script Artifact Stability

- `tests/scripts/**` output artifact names stay stable unless the same task updates the relevant parser and contract tests.
- `BLOCKED_ENV` split semantics remain stable and must not be widened to hide product regressions.
