# Decisions

- One-shot cutover.
- TDD required.
- End-state is worker-authoritative manifest / overlay / append-only extent-map.
- Freeze execution lane naming to branch `lt2/authoritative-overlay-cutover` and annotated pre-cutover tag `lt2-cutover-base`.
- Freeze publication vocabulary to `manifest generation publish`, `published extent record`, `durable manifest journal`, `reserve-on-stage, validate-before-publish, reclaim-after-retire`, and `manifest-unreachable + reader-unpinned + recovery-safe`.
- Freeze post-cutover truth model so `base_object_ready`, `committed_parts[]`, and resident-page heuristics are no longer runtime authority.
