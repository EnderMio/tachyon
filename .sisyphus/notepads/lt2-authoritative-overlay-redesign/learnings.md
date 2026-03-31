# Learnings

- Pending initial execution.
- Task 1 freezes a one-shot cutover lane with fixed branch `lt2/authoritative-overlay-cutover` and annotated pre-cutover tag `lt2-cutover-base`.
- The charter must preserve five invariant phrases verbatim to prevent vocabulary drift across publish, recovery, budget, and GC tasks.
- After cutover, `base_object_ready`, `committed_parts[]`, and resident-page heuristics are explicitly non-authoritative runtime signals.
