# V2 Experiment Document Rebuild Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create a new root-level document that rebuilds the lost long-form `v2` experiment doc from the `v1` blueprint while grounding every claim in the current repository’s real test runners and protocol wiring.

**Architecture:** Keep the old `v1` chapter skeleton, but rewrite each section around current repo truth. Classify coverage at the narrowest honest level (`default v2 protocol`, `protocol-selectable`, `runner-only/manual`, `blueprint-only`) and explicitly separate implemented behavior, partial coverage, and deferred blueprint items.

**Tech Stack:** Markdown documentation, shell/git inspection, existing benchmark runners and wrapper scripts in `tests/scripts/` and `tests/benchmarks/`

---

### Task 1: Lock the source set and outline

**Files:**
- Create: `docs/archive/实验设计与指标清单v2_重建版.md`
- Reference: `docs/archive/实验设计与指标清单.md`
- Reference: `docs/archive/实验设计与指标清单v2.md`
- Reference: `tests/scripts/run_v2_protocol_suite.sh`
- Reference: `docs/superpowers/specs/2026-03-20-v2-experiment-doc-design.md`

- [ ] **Step 1: Re-read the design spec and source docs**

Read:
- `docs/superpowers/specs/2026-03-20-v2-experiment-doc-design.md`
- `docs/archive/实验设计与指标清单.md`
- `docs/archive/实验设计与指标清单v2.md`

Expected: clear separation between `v1 blueprint`, `current short v2 summary`, and `new sibling rebuilt v2`.

- [ ] **Step 2: Extract the chapter skeleton from `v1`**

Capture the reusable chapter order for:
- experiment goals
- groups/workloads
- metrics
- correctness/stability/fault/sensitivity
- execution protocol
- deferred items

Expected: a section outline for the new file that preserves `v1` structure without copying stale claims.

- [ ] **Step 3: Draft the new document outline in the target file**

Create `docs/archive/实验设计与指标清单v2_重建版.md` with:
- title and scope note
- coverage-class legend
- main section headers in final order

Expected: an empty-but-structured document ready for grounded content.

### Task 2: Map real protocol suites to the old blueprint

**Files:**
- Modify: `docs/archive/实验设计与指标清单v2_重建版.md`
- Reference: `tests/scripts/run_v2_protocol_suite.sh`
- Reference: `tests/benchmarks/run_thesis_final_suite.py`
- Reference: `tests/benchmarks/run_cfitsio_suite.py`
- Reference: `tests/benchmarks/run_fits_real_world_suite.py`
- Reference: `tests/benchmarks/run_q1_evidence_suite.py`
- Reference: `tests/scripts/run_w5_ke7_matrix.sh`
- Reference: `tests/scripts/test_ke6_fault_matrix.sh`
- Reference: `tests/scripts/run_lt2_historical_gate.sh`
- Reference: `tests/scripts/run_v2_sensitivity_suite.sh`
- Reference: `tests/scripts/run_longtest_suite.py`

- [ ] **Step 1: Write the real suite inventory**

Describe the currently wired suite set:
- `thesis`
- `w4`
- `real_world`
- `w5`
- `ke6`
- `lt2_gate`
- `v2_sensitivity`
- `q1_evidence`
- `longtest`

Expected: the document states the true current protocol entry set and preserves the old short `v2` fact base.

- [ ] **Step 2: Add honest mapping tables**

For each suite or internal case/profile where needed, classify:
- coverage class
- nearest `v1` group/workload mapping
- whether it is a direct workload, a governance wrapper, or an evidence/meta suite

Expected: no forced mapping of governance wrappers into `G1/G2/G3` or `W1/W2/W3/W4`.

- [ ] **Step 3: Write default-vs-optional behavior notes**

Document defaults that materially shape interpretation, including:
- default protocol suite set
- wrapper suites being single-shot
- `w4` default matrix profile
- `lt2_gate` fixed single-run behavior inside protocol
- optional runner-only cases that are not part of default protocol

Expected: readers can distinguish shipped default behavior from selectable or manual capability.

### Task 3: Rewrite goals, groups, workloads, and metrics conservatively

**Files:**
- Modify: `docs/archive/实验设计与指标清单v2_重建版.md`
- Reference: `docs/archive/实验设计与指标清单.md`
- Reference: `tests/benchmarks/run_thesis_final_suite.py`
- Reference: `tests/benchmarks/run_cfitsio_suite.py`
- Reference: `tests/benchmarks/run_fits_real_world_suite.py`
- Reference: `tests/scripts/run_w5_ke7_matrix.sh`

- [ ] **Step 1: Rewrite experiment goals from `v1` into current-repo terms**

Keep the old research-question framing where useful, but phrase each question in terms of what current suites can actually support.

Expected: goals remain recognizable from `v1` without implying that every old metric path is already productized.

- [ ] **Step 2: Rewrite comparison groups and workloads with status labels**

State for each major `G`/`W` family whether it is:
- implemented now
- partially implemented
- blueprint-only

Call out approximations such as `shm_only` or protocol subsets without overstating equivalence to strict `v1` definitions.

Expected: readers understand both the old design intent and the current implementation gap.

- [ ] **Step 3: Rewrite metric coverage by scope**

For each metric family, state where it exists:
- default protocol
- protocol-selectable
- runner-only/manual
- partial only

Cover at least:
- app throughput/latency
- correctness outputs
- mechanism counters
- syscall/trace evidence
- longtest governance artifacts

Expected: no global metric claim appears without scope.

### Task 4: Rewrite correctness, longtest, fault, sensitivity, and limits

**Files:**
- Modify: `docs/archive/实验设计与指标清单v2_重建版.md`
- Reference: `tests/scripts/test_ke6_fault_matrix.sh`
- Reference: `tests/scripts/run_lt2_historical_gate.sh`
- Reference: `tests/scripts/run_v2_sensitivity_suite.sh`
- Reference: `tests/scripts/run_longtest_suite.py`

- [ ] **Step 1: Write correctness and governance sections**

Describe how correctness is currently evidenced through suites like `w5`, `lt2_gate`, `q1_evidence`, and `w4` runner checks.

Expected: correctness coverage is concrete and tied to actual outputs rather than abstract promises.

- [ ] **Step 2: Write stability, fault, and sensitivity coverage**

Separate:
- long-window coverage from `longtest` and `lt2_gate`
- real fault coverage from `ke6`
- parameter sweep coverage from `v2_sensitivity`

Expected: these sections reflect current runner behavior and avoid conflating them with the entire `v1` blueprint.

- [ ] **Step 3: Add environment/precondition and deferred-gap sections**

Document important execution limits, such as:
- object-store dependence
- environment-gated `BLOCKED_ENV` paths
- disk-backed output requirements
- optional observability tooling
- still-missing blueprint areas

Expected: `implemented` does not read as `universally runnable everywhere`.

### Task 5: Write execution protocol, artifact layout, and interpretation boundaries

**Files:**
- Modify: `docs/archive/实验设计与指标清单v2_重建版.md`
- Reference: `tests/scripts/run_v2_protocol_suite.sh`
- Reference: `tests/scripts/run_lt2_historical_gate.sh`
- Reference: `tests/scripts/run_w5_ke7_matrix.sh`
- Reference: `tests/scripts/run_longtest_suite.py`
- Reference: `tests/benchmarks/run_q1_evidence_suite.py`

- [ ] **Step 1: Write the execution protocol section**

Document the real protocol entrypoint, suite selection model, warmup/repeat behavior, wrapper single-shot behavior, and where defaults materially constrain interpretation.

Expected: the reader can tell what `run_v2_protocol_suite.sh` does by default and what requires explicit selection.

- [ ] **Step 2: Write the artifact layout section**

Describe the output layout and major artifact families, including protocol-level summaries and representative upstream runner artifacts retained by wrapper suites.

Expected: the reader can trace where protocol summaries end and upstream suite artifacts begin.

- [ ] **Step 3: Write the result-interpretation boundaries section**

State explicitly:
- where default protocol coverage ends,
- where protocol-selectable or manual capability begins,
- where environment limits can degrade coverage into `BLOCKED_ENV` or partial evidence.

Expected: the final document contains a dedicated anti-overclaim boundary section, not only scattered caveats.

### Task 6: Verify the rebuilt document before handoff

**Files:**
- Verify: `docs/archive/实验设计与指标清单v2_重建版.md`
- Verify: `docs/superpowers/specs/2026-03-20-v2-experiment-doc-design.md`
- Verify: `tests/scripts/run_v2_protocol_suite.sh`
- Verify: `tests/benchmarks/run_thesis_final_suite.py`
- Verify: `tests/benchmarks/run_cfitsio_suite.py`
- Verify: `tests/benchmarks/run_fits_real_world_suite.py`
- Verify: `tests/benchmarks/run_q1_evidence_suite.py`
- Verify: `tests/scripts/run_w5_ke7_matrix.sh`
- Verify: `tests/scripts/test_ke6_fault_matrix.sh`
- Verify: `tests/scripts/run_lt2_historical_gate.sh`
- Verify: `tests/scripts/run_v2_sensitivity_suite.sh`
- Verify: `tests/scripts/run_longtest_suite.py`

- [ ] **Step 1: Re-read the new document against the spec section by section**

Check that the file:
- preserves the existing short `v2`
- creates a new sibling document
- uses coverage classes consistently
- distinguishes default/selectable/manual/blueprint-only behavior
- includes execution protocol, artifact layout, and result-boundary sections

Expected: no section violates the spec’s anti-overclaim rules.

- [ ] **Step 2: Verify every major section against real entrypoints and defaults**

Check each major section against the exact runner or wrapper files that define the behavior, especially for:
- default suite membership
- default profiles and workloads
- repeat/history behavior
- artifact families and retained upstream outputs
- environment-gated behavior and `BLOCKED_ENV`-style limits

Expected: all major claims are traceable to current repo files.

- [ ] **Step 3: Deliver with file-path summary**

Prepare a concise handoff describing:
- the new file path
- how it differs from the old short `v2`
- what remains deferred from the original `v1` blueprint

Expected: the user can review the new document without ambiguity.
