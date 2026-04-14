# Design: Rebuild `docs/archive/实验设计与指标清单v2.md` Into A New Sibling Document

## Objective

Create a new sibling document derived from `docs/archive/实验设计与指标清单.md` and the current repo reality, instead of overwriting the existing archive document `docs/archive/实验设计与指标清单v2.md`.

The new document should serve as the rebuilt incremental `v2`: grounded in what the current repository can actually prove through real runners, wrappers, and artifacts, while preserving the older blueprint structure where useful.

## Inputs

- `docs/archive/实验设计与指标清单.md` is the long-form `v1` blueprint.
- `docs/archive/实验设计与指标清单v2.md` is the current short reality summary and should be preserved as-is.
- The current implementation reality is defined by the wired runners behind `tests/scripts/run_v2_protocol_suite.sh` and the directly related suite scripts and benchmark runners.

## Output Target

The rewrite should be written into a new archive sibling file rather than replacing the existing `docs/archive/实验设计与指标清单v2.md`.

Recommended default filename: `docs/archive/实验设计与指标清单v2_重建版.md`

If the user later requests a different name, the content plan remains the same.

## Chosen Approach

Use the `v1` chapter skeleton as the document backbone, but rewrite each section with explicit status labeling:

- `Implemented now`
- `Partially implemented`
- `Not implemented in current repo`

This preserves the original experiment-design shape while preventing future-facing blueprint content from being presented as already shipped behavior.

## Document Shape

The new `v2` document should follow this structure:

1. Document scope and writing rules
2. Experiment goals and research questions
3. Comparison groups
4. Workloads
5. Metric checklist
6. Correctness experiments
7. Stability and longtest coverage
8. Fault-injection coverage
9. Sensitivity coverage
10. Execution protocol and artifact layout
11. Result interpretation boundaries
12. Missing pieces and deferred blueprint items

## Content Rules

- Keep the `v1` conceptual vocabulary where it still helps the reader orient around the experiment plan.
- Map every concrete claim to a real current runner, wrapper, matrix, or artifact family.
- Distinguish between:
  - what is in the default `v2 protocol` run,
  - what exists in the repo but only behind optional flags or alternate profiles,
  - what remains blueprint-only.
- Be explicit when a historical `v1` concept is only approximated by current implementation.
- Avoid claiming paper-grade completeness where the repo only has partial observability or partial productization.

## Coverage Classification Requirement

The rewritten `v2` must use a consistent coverage class whenever it describes a capability, mode, or suite mapping:

- `default v2 protocol` = part of the default execution path of `bash tests/scripts/run_v2_protocol_suite.sh` without adding extra suite-selection or profile flags.
- `protocol-selectable` = reachable through `run_v2_protocol_suite.sh` by explicit suite selection or protocol-level flags, but not included in the default protocol path.
- `runner-only/manual` = available only by invoking an underlying runner or wrapper directly outside the default protocol entrypoint.
- `blueprint-only` = described in `v1` but not actually wired as a real current runnable path.

This classification must be visible in the document whenever a reader could otherwise confuse default protocol behavior with a capability that merely exists somewhere in an underlying runner.

For composite suites, classification must be done at the `case`, `profile`, or `mode` granularity when a suite contains materially different coverage internally. A single suite-level label is not enough if different internal cases map to different coverage classes.

## Required Real Mappings

The rewrite must explicitly anchor the document to the real current suite set:

- `thesis`
- `w4`
- `real_world`
- `w5`
- `ke6`
- `lt2_gate`
- `v2_sensitivity`
- `q1_evidence`
- `longtest`

It must also explain where these suites map onto the old `v1` model of `G1/G2/G3`, `W1/W2/W3/W4`, and the major metric families.

It must not force every suite into `G1/G2/G3` or `W1/W2/W3/W4` if that mapping is artificial. The rewrite should introduce a separate bucket for `meta-suite`, `evidence-suite`, or `governance-wrapper` cases such as `q1_evidence`, `lt2_gate`, `v2_sensitivity`, and `longtest` when they are not direct workload families.

Where mapping to old `v1` concepts is still useful, the rewrite should do so at the narrowest honest level: suite, case, profile, workload, or backend. It must avoid broad suite-level mapping when only some internal cases actually correspond to a given `G` or `W` family.

## Default-Behavior Grounding Requirement

The rewrite must distinguish actual default protocol behavior from optional capability in underlying runners and wrappers. It should explicitly account for defaults that materially change interpretation, including cases such as:

- `thesis` default backends and workload set versus optional runner support.
- `w4` defaulting to the `single` matrix profile inside protocol.
- wrapper suites remaining single-shot inside `run_v2_protocol_suite.sh` even when upstream tools support broader history or repeat modes.
- `lt2_gate` being pinned to `--repeat 1` inside protocol even though the upstream gate script supports repeated historical runs.

## Preconditions And Environment Limits

Whenever the rewritten `v2` marks something as `Implemented now` or `Partially implemented`, it must also state the important execution preconditions and environment limits when those limits affect whether a reader can actually run or trust the coverage. This includes, where relevant:

- object-store dependency or endpoint assumptions,
- disk-backed output requirements,
- longtest duration and resource expectations,
- optional observability tooling such as `strace`,
- suite behaviors that can resolve as `BLOCKED_ENV` or equivalent environment-gated outcomes.

The document should not let `implemented` read as `universally runnable in any environment`.

## Known Constraints To Preserve

- Do not present `ramfs_direct` as equivalent to a fully realized `G2` if the old blueprint defined `G2` more strictly.
- Do not claim a fully integrated network-fault or `tc netem` experiment matrix unless it is actually wired into current protocol execution.
- Do not claim that all paper-grade latency, syscall, CPU, or mechanism counters are uniformly available across all suites.
- Do not claim that the default `v2` protocol run covers the full breadth of the old blueprint when only a subset is wired by default.
- Do not collapse optional capability and default protocol behavior into one bucket.
- Do not treat KE6 fault scenarios, connectivity probes, or optional strace-enabled evidence paths as proof of uniform protocol-level network, observability, or paper-output coverage.
- Do not describe environment-dependent or partially wired features as generally available unless the section clearly marks their coverage class and execution preconditions.

## Output Style

- Write the new `v2` in Chinese, because the target root document and surrounding user-facing materials are Chinese.
- Keep the tone technical and evidence-oriented.
- Make the document longer and more explanatory than the current 41-line stub, but shorter and more disciplined than the old blueprint.
- Prefer tables or bullet matrices where they improve traceability from blueprint concept to actual runner.

## Metric Scope Requirement

Metric claims must be scoped per metric family rather than implied globally. For each major metric family in the rewritten `v2`, the document should say which suites, backends, or modes provide it:

- by default in protocol,
- only through protocol-selectable modes,
- only through runner-only or manual paths,
- or only partially.

This is especially important for latency distributions, syscall/trace evidence, CPU/system metrics, mechanism counters, and longtest governance artifacts.

## Validation Plan

Before writing the new sibling `v2` document:

1. Re-read `v1` to preserve its intended structure.
2. Re-read the currently wired suite scripts and runners to avoid stale claims.
3. Verify every major section against real entrypoints, defaults, and output artifacts.
4. Ensure the final text clearly separates `implemented`, `partial`, and `deferred` items.

## Out Of Scope

- No changes to test code or suite behavior.
- No attempt to make the repository conform to the old blueprint.
- No restoration of the lost backup file verbatim; the task is to reconstruct a better, reality-grounded `v2`, not to guess the exact deleted text.
- No overwrite of the current `docs/archive/实验设计与指标清单v2.md` file.
