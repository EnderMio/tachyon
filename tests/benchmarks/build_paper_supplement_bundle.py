#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
from collections import defaultdict
from itertools import combinations
from statistics import fmean, stdev
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import benchmark_provenance


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
BENCH_RUNS_ROOT = REPO_ROOT / "tests/benchmarks/runs"
V2_PROTOCOL_RUNS_ROOT = BENCH_RUNS_ROOT / "v2_protocol"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "docs/review/paper_supplement_bundle"
DEFAULT_THESIS_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_t3_thesis_r30_w2_dropcache_20260429_perf_r2"
DEFAULT_COMPLETION_EVIDENCE_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_t3_completion_evidence_20260429_perf"
DEFAULT_REALWORLD_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_t3_realworld_r4_20260416_homefs"
DEFAULT_W4_DIR = REPO_ROOT / "tests/benchmarks/runs/v2_protocol/paper_t3_w4_r1_20260416"
DEFAULT_W4_MATRIX_CREATE_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_w4_create_matrix_v1_20260420"
DEFAULT_W4_MATRIX_UPDATE_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_w4_update_matrix_v1_20260420"
DEFAULT_W4_MATRIX_CREATE_TACHYON_REFRESH_DIR = REPO_ROOT / "tests/benchmarks/runs/cfitsio_w4_paper_create_regress_1776745213"
DEFAULT_W4_MATRIX_UPDATE_TACHYON_REFRESH_DIR = REPO_ROOT / "tests/benchmarks/runs/cfitsio_w4_paper_update_leasefix_1776743107"
DEFAULT_RECOVERY_SMOKE_DIR = REPO_ROOT / ".tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e"
DEFAULT_KE6_DIR = REPO_ROOT / ".tachyon-validation/ke6_smokes/paper_t4_ke6_full_20260416_fixnetem"
DEFAULT_F5_SWEEP_DIR = REPO_ROOT / ".tachyon-validation/experiments/bpv1_full_after_off_fix_20260415"
DEFAULT_LT2_DIR = REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_12h_worker_split_20260413_230436"
DEFAULT_LT2_RUN_DIR = (
    DEFAULT_LT2_DIR /
    "runs/lt2_acceptance_12h_worker_split_20260413_230436_gt_shm_read50_write50"
)
RUNTIME_TELEMETRY_MANIFEST_NAME = "runtime_telemetry_manifest.json"
DEFAULT_RUNTIME_TELEMETRY_RUN_DIRS: Sequence[pathlib.Path] = (
    REPO_ROOT / "tests/benchmarks/runs/runtime_telemetry_smoke_thesis_triplet_v1",
    REPO_ROOT / "tests/benchmarks/runs/runtime_telemetry_smoke_realworld",
)
DEFAULT_RUNTIME_RECOVERY_SEARCH_ROOT = REPO_ROOT / ".tachyon-validation/recovery_smokes"
DEFAULT_RUNTIME_KE6_SEARCH_ROOT = REPO_ROOT / ".tachyon-validation/ke6_smokes"
DEFAULT_F5_STAGE_LENGTH_RUNS: Sequence[Tuple[str, pathlib.Path]] = (
    ("1m", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_live/lt2_acceptance_1m_runtime_guard_pid_r2"),
    ("10m", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_live/lt2_acceptance_10m_main_altbuild_r1"),
    ("30m", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_live/lt2_acceptance_live_30m_20260411_231832"),
    ("2h", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_live_r1"),
    ("12h", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_12h_worker_split_20260413_230436"),
)
DEFAULT_F5_SYNC_FREQUENCY_RUNS: Sequence[Tuple[str, int, pathlib.Path]] = (
    ("f0", 0, REPO_ROOT / "tests/benchmarks/runs/paper_f5_syncfreq_v2_f0_20260416"),
    ("f1", 1, REPO_ROOT / "tests/benchmarks/runs/paper_f5_syncfreq_v2_f1_20260416"),
    ("f8", 8, REPO_ROOT / "tests/benchmarks/runs/paper_f5_syncfreq_v3_f8_20260416"),
    ("f32", 32, REPO_ROOT / "tests/benchmarks/runs/paper_f5_syncfreq_v3_f32_20260416"),
)
DEFAULT_F5_BACKEND_FLUCTUATION_DIR = REPO_ROOT / ".tachyon-validation/experiments/paper_f5_backend_fluctuation_20260416"
DEFAULT_F4_RT_CLOSURE_RUN_DIR = REPO_ROOT / "tests/benchmarks/runs/rt-closure-mu-evict-clean-var-10x-20260427"
DEFAULT_X8_JOINT_SWEEP_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_x8_joint_sweep_20260429_perf"
X8_EXPECTED_WORKING_SET_MIB: Sequence[int] = (8, 16, 24, 32)
X8_EXPECTED_FSYNC_INTERVAL_OPS: Sequence[int] = (0, 1, 8, 32)
DEFAULT_D2_THESIS_BASE_DIRS: Sequence[pathlib.Path] = (DEFAULT_THESIS_DIR,)
DEFAULT_D2_REALWORLD_BASE_DIRS: Sequence[pathlib.Path] = (DEFAULT_REALWORLD_DIR,)
DEFAULT_D2_W4_BASE_DIRS: Sequence[pathlib.Path] = (DEFAULT_W4_DIR,)
DEFAULT_D2_THESIS_EXTRA_PREFIXES: Sequence[str] = ()
DEFAULT_D2_REALWORLD_EXTRA_PREFIXES: Sequence[str] = ("paper_d2_realworld_",)
DEFAULT_D2_W4_PROTOCOL_EXTRA_PREFIXES: Sequence[str] = ("paper_d2_w4_",)
T4_RECOVERY_PREFIXES: Sequence[str] = ("paper_t4_smoke_", "paper_d2_t4_recovery_")
T4_KE6_PREFIXES: Sequence[str] = ("paper_t4_ke6_", "paper_d2_t4_ke6_", "runtime_telemetry_ke6_")
DEFAULT_T5_THESIS_RUNS: Dict[str, pathlib.Path] = {
    "baseline": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_baseline_20260416",
    "sync_persist": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_sync_persist_20260416",
    "upload_done_ack": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_upload_done_ack_20260416",
    "frontend_managed_off": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_frontend_managed_off_20260416",
}
DEFAULT_T5_REALWORLD_RUNS: Dict[str, pathlib.Path] = {
    "baseline": REPO_ROOT / "tests/benchmarks/runs/paper_t5_realworld_baseline_20260416",
    "sync_persist": REPO_ROOT / "tests/benchmarks/runs/paper_t5_realworld_sync_persist_20260416",
    "upload_done_ack": REPO_ROOT / "tests/benchmarks/runs/paper_t5_realworld_upload_done_ack_20260416",
    "frontend_managed_off": REPO_ROOT / "tests/benchmarks/runs/paper_t5_realworld_frontend_managed_off_20260416",
}
DEFAULT_T5_THESIS_EXTENDED_RUNS: Dict[str, pathlib.Path] = {
    "baseline": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_extended_baseline_20260420",
    "sync_persist": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_extended_sync_persist_20260420",
    "upload_done_ack": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_extended_upload_done_ack_20260420",
    "frontend_managed_off": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_extended_frontend_managed_off_20260420",
}
DEFAULT_T5_CFITSIO_RUNS: Dict[str, pathlib.Path] = {
    "baseline": REPO_ROOT / "tests/benchmarks/runs/paper_t5_cfitsio_baseline_20260420",
    "sync_persist": REPO_ROOT / "tests/benchmarks/runs/paper_t5_cfitsio_sync_persist_20260420",
    "upload_done_ack": REPO_ROOT / "tests/benchmarks/runs/paper_t5_cfitsio_upload_done_ack_20260420",
    "frontend_managed_off": REPO_ROOT / "tests/benchmarks/runs/paper_t5_cfitsio_frontend_managed_off_20260420",
}
T5_LANE_METADATA: Dict[str, Dict[str, str]] = {
    "sync_persist": {
        "ablation_item": "去掉异步写回",
        "benefit_breakdown": "收益主要来自异步写回把对象上传从应用关键路径移走；关闭后，写入后的同步等待与 close/barrier 等待重新回到前台。",
        "lane_definition": "TACHYON_EXPERIMENT_WRITEBACK_MODE=sync_persist",
        "validity_note": "真实 lane；同一产品代码路径下运行，不使用 shm_only/native_posix 代替。当前数值来自最小 workload，适合说明方向与收益来源，不直接替代主结果量级。",
    },
    "upload_done_ack": {
        "ablation_item": "改变阶段确认策略",
        "benefit_breakdown": "收益主要来自把确认点前移到上传完成，减少应用等待 manifest publish 的时间；代价是确认语义不再等同于严格 publish-ack。",
        "lane_definition": "TACHYON_EXPERIMENT_CONFIRMATION_MODE=upload_done_ack",
        "validity_note": "真实 lane；它改变的是 ack 时点，不代表更强语义，必须与 baseline 的 strict_publish_ack 区分解释。当前数值来自最小 workload，适合说明方向与收益来源，不直接替代主结果量级。",
    },
    "frontend_managed_off": {
        "ablation_item": "去掉前端受管状态",
        "benefit_breakdown": "收益主要来自前端受管页态、共享页池与后台数据面复用；关闭后，前端改为本地 stage 文件，再由 worker 整文件提交到对象存储。",
        "lane_definition": "TACHYON_EXPERIMENT_FRONTEND_MANAGED=off + TACHYON_EXPERIMENT_FRONTEND_STAGE_ROOT=<run-specific stage root>",
        "validity_note": "真实 lane；不使用 native_posix/shm_only 冒充。当前实现用本地 stage 文件替代前端共享页态，保留 worker/S3 后端链路，属于工程上最接近目标语义的最小实现。当前数值来自最小 workload，适合说明方向与收益来源，不直接替代主结果量级。",
    },
}

T1_FIELDS = (
    "CPU 型号/核数",
    "内存",
    "磁盘/文件系统",
    "对象存储后端类型/版本",
    "网络环境",
    "Linux 版本",
    "编译器/运行时版本",
    "页大小",
    "页池容量",
    "对象分段大小",
    "后台并发度",
    "背压阈值",
)
BACKEND_ALIAS = {
    "native_posix": "posix",
    "shm_only": "ramfs",
    "tachyon": "gateway",
}
BACKEND_DISPLAY_NAME = {
    "native_posix": "本地文件",
    "shm_only": "前台页池",
    "tachyon": "对象网关",
}
WORKLOAD_DISPLAY_NAME = {
    "sequential": "顺序大文件",
    "random64k": "随机 64KiB",
    "w2_small_random_seek": "小随机读写",
    "mixed": "混合 I/O",
    "w3_cfitsio_trace": "CFITSIO 轨迹重放",
    "pipeline_transform": "图像转换流水线",
    "create": "CFITSIO 创建",
    "update": "CFITSIO 更新",
    "thesis:sequential": "顺序大文件",
    "thesis:random64k": "随机 64KiB",
    "thesis:w2_small_random_seek": "小随机读写",
    "thesis:mixed": "混合 I/O",
    "thesis:w3_cfitsio_trace": "CFITSIO 轨迹重放",
    "realworld:pipeline_transform": "图像转换流水线",
    "w4:create": "CFITSIO 创建",
    "w4:update": "CFITSIO 更新",
}
F4_ECDF_COMMON_APIS: Sequence[str] = ("open", "read", "write", "lseek", "fstat", "close")
MAIN_PAPER_FIGURES: Sequence[str] = (
    "figures/f1_system_architecture.svg",
    "figures/f2_write_confirmation_lifecycle.svg",
    "figures/f4_thesis_elapsed.svg",
    "figures/f4_api_k_vector.svg",
    "figures/f4_residual_breakdown.svg",
    "figures/f6_boundary_decoupling.svg",
)
MAIN_PAPER_FIGURE_SET = set(MAIN_PAPER_FIGURES)
EXPLICIT_EVIDENCE_FIGURES: Sequence[str] = (
    "figures/f26_single_run_longrun_recovery.svg",
)
EXPLICIT_EVIDENCE_FIGURE_SET = set(EXPLICIT_EVIDENCE_FIGURES)
WRITE_AUXILIARY_PAPER_FIGURES = os.environ.get("TACHYON_PAPER_AUX_FIGURES", "").strip() == "1"
EXCLUDED_PAPER_FIGURES: Sequence[str] = (
    "figures/f2_write_path_sequence.svg",
    "figures/f3_recovery_flow.svg",
    "figures/f4_realworld_sync_wait.svg",
    "figures/f4_realworld_throughput.svg",
    "figures/f4_realworld_write_p95.svg",
    "figures/f5_backend_fluctuation_sync_wait.svg",
    "figures/f5_backend_fluctuation_throughput.svg",
    "figures/f5_stage_length_read_p99.svg",
    "figures/f5_stage_length_throughput.svg",
    "figures/f5_sync_frequency_sync_wait.svg",
    "figures/f5_sync_frequency_throughput.svg",
    "figures/f5_workingset_read_p99.svg",
    "figures/f5_workingset_throughput.svg",
    "figures/f6_research_problem_scope.svg",
    "figures/f7_three_layer_tension.svg",
    "figures/f8_stage_synchronous_timeline.svg",
    "figures/f9_minimal_contract_layers.svg",
    "figures/f10_state_transition.svg",
    "figures/f11_confirmation_boundary.svg",
    "figures/f12_module_observability_map.svg",
    "figures/f13_observation_pipeline.svg",
    "figures/f14_runtime_overview.svg",
    "figures/f15_frontend_resource_evolution.svg",
    "figures/f16_backend_writeback_evolution.svg",
    "figures/f17_sync_sequence.svg",
    "figures/f18_epoch_progress.svg",
    "figures/f19_barrier_window.svg",
    "figures/f20_fault_injection_timeline.svg",
    "figures/f21_recovery_convergence.svg",
    "figures/f24_object_request_mix.svg",
    "figures/f25_recovery_stage_durations.svg",
    "figures/f26_applicability_map.svg",
    "figures/x1_sequential_single_run.svg",
    "figures/x2_random64k_single_run.svg",
    "figures/x3_mixed_single_run.svg",
    "figures/x4_pipeline_transform_single_run.svg",
    "figures/x9_backend_fluctuation_sync_wait.svg",
    "figures/x10_abnormal_sample_snapshots.svg",
    "figures/x6_queue_depth_sync_wait_correlation.svg",
    "figures/x7_dirty_ratio_throughput_correlation.svg",
    "figures/f22_ablation_contribution.svg",
    "figures/f23_workingset_offset_heatmap.svg",
    "figures/w4_tachyon_matrix.svg",
    "figures/w4_backend_comparison_matrix.svg",
    "figures/w4_parameter_matrix.svg",
    "figures/x5_ke6_fault_heatmap.svg",
)
EXCLUDED_PAPER_FIGURE_SET = set(EXCLUDED_PAPER_FIGURES)
FIGURE_CURATION_DECISION_ROWS: Sequence[Tuple[str, str, str, str, str, str]] = (
    (
        "figures/f1_system_architecture.svg",
        "main",
        "Fig.1",
        "front_admission_and_gateway_positioning",
        "Only architecture figure directly establishes the standard file API to object storage gateway position",
        "Completed: caption scope is semantics and gateway positioning rather than speed-only framing",
    ),
    (
        "figures/f2_write_confirmation_lifecycle.svg",
        "main",
        "Fig.2",
        "front_admission_local_visibility_stage_confirmation_confirmed_version_safety",
        "Merged lifecycle figure replacing the separate write path stage sync confirmation recovery contract and state diagrams",
        "Completed: use as the only main-text Fig.2 lifecycle figure",
    ),
    (
        "figures/f2_write_path_sequence.svg",
        "absorbed_source",
        "Fig.2",
        "front_admission_and_local_visibility",
        "Overlaps with stage sync and confirmation boundary figures",
        "Absorbed into Fig.2 lifecycle figure; SVG excluded from curated bundle",
    ),
    (
        "figures/f8_stage_synchronous_timeline.svg",
        "absorbed_source",
        "Fig.2",
        "stage_confirmation",
        "Overlaps with write path and confirmation boundary figures",
        "Absorbed into Fig.2 lifecycle figure; SVG excluded from curated bundle",
    ),
    (
        "figures/f11_confirmation_boundary.svg",
        "absorbed_source",
        "Fig.2",
        "stage_confirmation",
        "Confirmation boundary belongs in the lifecycle figure",
        "Absorbed into Fig.2 lifecycle figure; SVG excluded from curated bundle",
    ),
    (
        "figures/f3_recovery_flow.svg",
        "absorbed_source",
        "Fig.2",
        "confirmed_version_safety",
        "Recovery is now explained by the confirmed-version boundary in the lifecycle figure",
        "Absorbed into Fig.2 lifecycle figure; SVG excluded from curated bundle",
    ),
    (
        "figures/f9_minimal_contract_layers.svg",
        "absorbed_source",
        "Fig.2",
        "contract_definition",
        "Contract layers are now carried by the lifecycle figure and prose",
        "Absorbed into Fig.2 lifecycle figure; SVG excluded from curated bundle",
    ),
    (
        "figures/f10_state_transition.svg",
        "absorbed_source",
        "Fig.2",
        "confirmed_version_safety",
        "State-machine detail is too fine-grained for a standalone main figure",
        "Absorbed into Fig.2 lifecycle figure; SVG excluded from curated bundle",
    ),
    (
        "figures/f4_thesis_elapsed.svg",
        "main",
        "Fig.3",
        "performance_benefit_range",
        "Shows end-to-end capability cost across storage modes",
        "Completed: retitled as end-to-end completion time and framed as capability-cost tradeoff",
    ),
    (
        "figures/f4_api_k_vector.svg",
        "main",
        "Fig.4",
        "performance_benefit_range",
        "Shows foreground admission cost reduction",
        "Completed: fsync and fdatasync are foreground return costs, not remote object durability",
    ),
    (
        "figures/f4_residual_breakdown.svg",
        "main",
        "Fig.5",
        "performance_benefit_range",
        "Explains where the foreground savings are paid back",
        "Completed: redrawn with thesis-only representative workloads and renamed to time decomposition",
    ),
    (
        "figures/f6_boundary_decoupling.svg",
        "main",
        "Fig.6",
        "boundary_and_decoupling",
        "Combines remote-upload/local-release decoupling with the working-set and sync-frequency benefit boundary",
        "Completed: use as the only main-text boundary figure",
    ),
    (
        "figures/f4_rt_wan_evict_decoupling.svg",
        "main_panel",
        "Fig.6",
        "boundary_and_decoupling",
        "Directly proves remote upload and local release are decoupled",
        "Completed: used as panel A in boundary/decoupling figure",
    ),
    (
        "figures/x8_workingset_sync_heatmap.svg",
        "main_panel",
        "Fig.6",
        "benefit_boundary",
        "Directly supports the T6 benefit-boundary claim",
        "Completed: used as panel B with effective and ineffective regions marked",
    ),
    (
        "figures/f4_rt_gate_closure.svg",
        "appendix",
        "N/A",
        "reliability_wait_model",
        "Model validation is useful but only main-text-worthy if RT theory is a primary contribution",
        "Retained as data/index support; SVG excluded from figures because only main slots remain",
    ),
    (
        "figures/f4_api_k_ecdf.svg",
        "appendix",
        "N/A",
        "api_cost_distribution",
        "Statistical support for the API k vector but too large for main text",
        "Retained as data/index support; SVG excluded from figures because only main slots remain",
    ),
    (
        "figures/f4_api_k_distribution_density.svg",
        "appendix_low_priority",
        "N/A",
        "api_cost_distribution",
        "Supplemental visualization with lower self-contained value than ECDF",
        "Retained as low-priority data/index support; SVG excluded from figures",
    ),
    (
        "figures/f4_api_call_vector.svg",
        "appendix_or_table",
        "N/A",
        "api_vector_source",
        "Too many labels for main text but useful for auditability",
        "Retained as table/data source for auditability; SVG excluded from figures",
    ),
    (
        "figures/f22_ablation_contribution.svg",
        "appendix",
        "N/A",
        "ablation_support",
        "Ablation evidence is useful but not part of the minimal T6 main claim chain",
        "Demoted to data/table evidence; SVG excluded from curated bundle",
    ),
    (
        "figures/f23_workingset_offset_heatmap.svg",
        "appendix_conditional",
        "N/A",
        "w4_access_locality",
        "Large evidence base but weak self-explanation",
        "Demoted to data/table evidence; SVG excluded from curated bundle",
    ),
    (
        "figures/w4_tachyon_matrix.svg",
        "appendix_or_table",
        "N/A",
        "cfitsio_coverage",
        "Shows CFITSIO coverage but is too tall and dense for main text",
        "Demoted to table evidence; SVG excluded from curated bundle",
    ),
    (
        "figures/w4_backend_comparison_matrix.svg",
        "appendix_or_table",
        "N/A",
        "cfitsio_backend_comparison",
        "Too tall and dense for main text",
        "Demoted to table evidence; SVG excluded from curated bundle",
    ),
    (
        "figures/w4_parameter_matrix.svg",
        "appendix_low_priority",
        "N/A",
        "cfitsio_parameter_matrix",
        "Overlaps with backend comparison matrix",
        "Demoted to table evidence; SVG excluded from curated bundle",
    ),
    (
        "figures/x5_ke6_fault_heatmap.svg",
        "appendix_or_table",
        "N/A",
        "recovery_fault_matrix",
        "Functionality evidence is important but T4 table is clearer",
        "Demoted to T4 table evidence; SVG excluded from curated bundle",
    ),
    (
        "figures/x6_queue_depth_sync_wait_correlation.svg",
        "table_only",
        "N/A",
        "boundary_support",
        "Only 12 data rows and weak visual advantage",
        "Demoted to small table or prose evidence; SVG excluded from curated bundle",
    ),
    (
        "figures/x7_dirty_ratio_throughput_correlation.svg",
        "table_only",
        "N/A",
        "boundary_support",
        "Only 12 data rows and weak visual advantage",
        "Demoted to small table or prose evidence; SVG excluded from curated bundle",
    ),
)
KE6_DISPLAY_LABEL = {
    "runtime": "运行期",
    "recover": "恢复期",
    "verify": "校验期",
    "recover_success_and_restart_ready": "恢复成功",
    "runtime_fault_observed": "运行期故障",
    "recover_fault_observed": "恢复期故障",
    "verify_fault_observed": "校验期故障",
    "explicit_env_block": "环境阻塞",
    "success": "成功",
    "expected_fault": "预期故障",
    "PASS": "通过",
    "FAIL": "失败",
    "NA": "-",
}
W4_PARAMETER_MATRIX_BACKEND_ORDER = ("native_posix", "shm_only", "tachyon")
BACKEND_COLOR_MAP = {
    "native_posix": "#475569",
    "shm_only": "#6b7280",
    "tachyon": "#111827",
}
TITLE_FONT_FAMILY = "Times New Roman, SimSun, Songti SC, STSong, Noto Serif CJK SC, serif"
BODY_FONT_FAMILY = "Times New Roman, SimSun, Songti SC, STSong, Noto Serif CJK SC, serif"
FIGURE_TITLE_FONT_SIZE = 28
FIGURE_TITLE_Y_COMPACT = 42
FIGURE_SUBTITLE_Y_COMPACT = 72
MONOCHROME_ALLOWED_HEX = {
    "#000000",
    "#111111",
    "#111827",
    "#1f2937",
    "#333333",
    "#334155",
    "#374151",
    "#444444",
    "#475569",
    "#4b5563",
    "#555555",
    "#64748b",
    "#666666",
    "#6b7280",
    "#777777",
    "#888888",
    "#999999",
    "#aaaaaa",
    "#bbbbbb",
    "#c0c0c0",
    "#cbd5e1",
    "#d1d5db",
    "#d6d6d6",
    "#d8d8d8",
    "#dddddd",
    "#e5e5e5",
    "#e5e7eb",
    "#eeeeee",
    "#f3f4f6",
    "#f5f5f5",
    "#f8f8f8",
    "#fafafa",
    "#ffffff",
}
FIGURE_TITLE_PREFIXES = (
    "F1 ",
    "F2 ",
    "F3 ",
    "F4-1 ",
    "F4-2 ",
    "F4-3 ",
    "F4-4 ",
    "F5-1 ",
    "F5-2 ",
    "F5-3 ",
    "F5-4 ",
    "F5-5 ",
    "F5-6 ",
    "F5-7 ",
    "F5-8 ",
)
T4_KE6_PRODUCT_SCENARIOS: Sequence[str] = (
    "kill_write",
    "kill_barrier",
    "kill_close",
    "runtime_netem_blackhole",
    "endpoint_unreachable",
    "bucket_invalid",
    "object_missing",
)
T4_KE6_PRODUCT_SCENARIO_SET = frozenset(T4_KE6_PRODUCT_SCENARIOS)
SPLIT_COMPLETION_METRICS: Dict[str, str] = {
    "foreground_completion_seconds": "foreground_completion_seconds",
    "background_object_store_completion_seconds": "background_object_store_completion_seconds",
    "background_completion_after_foreground_seconds": "background_completion_after_foreground_seconds",
    "backend_drain_completion_seconds": "backend_drain_completion_seconds",
    "backend_drain_after_foreground_seconds": "backend_drain_after_foreground_seconds",
}
T3_MAIN_RESULT_FIELDS: Tuple[str, ...] = (
    "workload",
    "backend",
    "elapsed_seconds_mean",
    "throughput_mib_per_s_mean",
    "write_avg_latency_us_mean",
    "read_avg_latency_us_mean",
    "write_p95_us_mean",
    "write_p99_us_mean",
    "read_p95_us_mean",
    "read_p99_us_mean",
    "sync_wait_seconds_mean",
    "foreground_completion_seconds_mean",
    "background_object_store_completion_seconds_mean",
    "background_completion_after_foreground_seconds_mean",
    "backend_drain_completion_seconds_mean",
    "backend_drain_after_foreground_seconds_mean",
    "completion_contract_ok_count",
    "completion_contract_checkpoint_only_count",
    "completion_contract_insufficient_evidence_count",
)
T4_KE6_EXPECTED_RESULTS: Dict[str, str] = {
    "kill_write": "recover_success_and_restart_ready",
    "kill_barrier": "recover_success_and_restart_ready",
    "kill_close": "recover_success_and_restart_ready",
    "runtime_netem_blackhole": "runtime_fault_observed_or_explicit_env_block",
    "endpoint_unreachable": "recover_fault_observed",
    "bucket_invalid": "recover_fault_observed",
    "object_missing": "verify_fault_observed",
}


def load_t4_ke6_product_scenarios(ke6_dir: pathlib.Path) -> List[Dict[str, Any]]:
    result = load_json(ke6_dir / "result.json")
    scenarios = result.get("scenarios", [])
    scenario_map: Dict[str, Dict[str, Any]] = {}
    duplicates: List[str] = []
    unexpected: List[str] = []
    for item in scenarios:
        name = str(item.get("scenario") or "").strip()
        if not name:
            continue
        if name not in T4_KE6_PRODUCT_SCENARIO_SET:
            unexpected.append(name)
            continue
        if name in scenario_map:
            duplicates.append(name)
            continue
        scenario_map[name] = item

    missing = [name for name in T4_KE6_PRODUCT_SCENARIOS if name not in scenario_map]
    if missing or duplicates or unexpected:
        detail = []
        if missing:
            detail.append(f"missing={missing}")
        if duplicates:
            detail.append(f"duplicates={duplicates}")
        if unexpected:
            detail.append(f"unexpected={unexpected}")
        raise RuntimeError(f"KE6 product-scope scenario set mismatch: {'; '.join(detail)}")
    return [scenario_map[name] for name in T4_KE6_PRODUCT_SCENARIOS]


def derive_t4_ke6_actual_result(scenario: Dict[str, Any]) -> str:
    scenario_name = str(scenario.get("scenario") or "").strip()
    final_result = str(scenario.get("final_result") or "").strip().upper()
    scenario_result = str(scenario.get("scenario_result") or "").strip().upper()
    recover_result = str(scenario.get("recover_result") or "").strip()
    fault_observed_stage = str(scenario.get("fault_observed_stage") or "").strip()
    session_id_after_restart_ready = str(scenario.get("session_id_after_restart_ready") or "").strip()

    if final_result == "SKIP" or scenario_result == "SKIP":
        return "explicit_env_block"
    if (
        scenario_name in {"kill_write", "kill_barrier", "kill_close"}
        and recover_result == "success"
        and session_id_after_restart_ready
        and session_id_after_restart_ready != "NA"
    ):
        return "recover_success_and_restart_ready"
    if scenario_name == "runtime_netem_blackhole" and fault_observed_stage == "runtime":
        return "runtime_fault_observed"
    if fault_observed_stage == "recover" and recover_result == "expected_fault":
        return "recover_fault_observed"
    if fault_observed_stage == "verify" and final_result == "PASS":
        return "verify_fault_observed"
    return recover_result or final_result or "unknown"


def collect_t4_ke6_product_counts(ke6_dir: pathlib.Path) -> Dict[str, int]:
    counts: Dict[str, int] = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    for scenario in load_t4_ke6_product_scenarios(ke6_dir):
        key = str(scenario.get("scenario_result") or "").strip().upper()
        if key in counts:
            counts[key] += 1
    return counts


def format_t4_ke6_product_summary(ke6_dir: pathlib.Path) -> str:
    counts = collect_t4_ke6_product_counts(ke6_dir)
    parts = [f"{counts[key]} {key}" for key in ("PASS", "FAIL", "SKIP") if counts[key] > 0]
    return " / ".join(parts) if parts else "0 scenarios"


def load_json(path: pathlib.Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def read_tsv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def read_key_value_file(path: pathlib.Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def write_csv(path: pathlib.Path, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(list(header))
        for row in rows:
            writer.writerow(list(row))


def write_text(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(path: pathlib.Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def remove_outputs(output_dir: pathlib.Path, relative_paths: Sequence[str]) -> None:
    for relative_path in relative_paths:
        path = output_dir / relative_path
        if path.exists():
            path.unlink()


def bundle_relpath(output_dir: pathlib.Path, path: pathlib.Path) -> str:
    try:
        return str(path.resolve().relative_to(output_dir.resolve()))
    except Exception:
        return relpath(path)


def normalize_bundle_reference(output_dir: pathlib.Path, reference: Any) -> str:
    text = str(reference or "").strip()
    if not text:
        return ""
    path = pathlib.Path(text)
    if not path.is_absolute():
        candidate_output = output_dir / path
        if candidate_output.exists():
            return str(path)
        return text
    return bundle_relpath(output_dir, path)


def output_relative_reference(output_dir: pathlib.Path, reference: Any) -> str:
    text = str(reference or "").strip()
    if not text:
        return ""
    path = pathlib.Path(text)
    candidates = [path] if path.is_absolute() else [output_dir / path, REPO_ROOT / path]
    for candidate in candidates:
        if candidate.exists():
            return bundle_relpath(output_dir, candidate)
    return text


def relpath(path: pathlib.Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except Exception:
        return str(path.resolve())


def file_mtime(path: pathlib.Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def safe_load_json(path: pathlib.Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    data = load_json(path)
    if isinstance(data, dict):
        return data
    return {}


def safe_read_csv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    if not path.is_file():
        return []
    return read_csv_rows(path)


def safe_read_jsonl(path: pathlib.Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            item = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def strip_figure_prefix(title: str) -> str:
    for prefix in FIGURE_TITLE_PREFIXES:
        if title.startswith(prefix):
            return title[len(prefix):]
    return title


def display_backend_label(label: str) -> str:
    return BACKEND_DISPLAY_NAME.get(label, label)


def display_workload_label(label: str) -> str:
    raw = str(label)
    if raw in WORKLOAD_DISPLAY_NAME:
        return WORKLOAD_DISPLAY_NAME[raw]
    if ":" in raw:
        suite, workload = raw.split(":", 1)
        if workload in WORKLOAD_DISPLAY_NAME:
            return WORKLOAD_DISPLAY_NAME[workload]
    return raw.replace("_", " ")


def main_paper_figure_reference(reference: Any, output_dir: pathlib.Path = DEFAULT_OUTPUT_DIR) -> str:
    relative_path = output_relative_reference(output_dir, reference)
    return relative_path if relative_path in MAIN_PAPER_FIGURE_SET else ""


def filter_paper_figure_paths(paths: Sequence[Any], output_dir: pathlib.Path = DEFAULT_OUTPUT_DIR) -> List[str]:
    filtered: List[str] = []
    seen: set[str] = set()
    for path in paths:
        relative_path = main_paper_figure_reference(path, output_dir)
        if not relative_path or relative_path in seen:
            continue
        filtered.append(relative_path)
        seen.add(relative_path)
    return filtered


def filter_display_figure_paths(paths: Sequence[Any], output_dir: pathlib.Path = DEFAULT_OUTPUT_DIR) -> List[str]:
    filtered: List[str] = []
    seen: set[str] = set()
    allowed = MAIN_PAPER_FIGURE_SET | EXPLICIT_EVIDENCE_FIGURE_SET
    for path in paths:
        relative_path = output_relative_reference(output_dir, path)
        if relative_path not in allowed or relative_path in seen:
            continue
        filtered.append(relative_path)
        seen.add(relative_path)
    return filtered


def remove_non_main_paper_figures(output_dir: pathlib.Path) -> None:
    figures_dir = output_dir / "figures"
    if not figures_dir.is_dir():
        return
    for path in figures_dir.glob("*.svg"):
        relative_path = bundle_relpath(output_dir, path)
        if relative_path not in MAIN_PAPER_FIGURE_SET | EXPLICIT_EVIDENCE_FIGURE_SET:
            path.unlink()


def remove_excluded_paper_figures(
    output_dir: pathlib.Path,
    *,
    keep_auxiliary_figures: bool = WRITE_AUXILIARY_PAPER_FIGURES,
) -> None:
    for relative_path in EXCLUDED_PAPER_FIGURE_SET:
        path = output_dir / relative_path
        if path.is_file():
            path.unlink()
    if not keep_auxiliary_figures:
        remove_non_main_paper_figures(output_dir)


def should_write_paper_figure(relative_path: str, *, write_auxiliary_figures: bool = True) -> bool:
    return write_auxiliary_figures or relative_path in MAIN_PAPER_FIGURE_SET


def write_paper_figure(
    output_dir: pathlib.Path,
    relative_path: str,
    svg_text: str,
    written: List[str],
    *,
    write_auxiliary_figures: bool = True,
) -> Optional[pathlib.Path]:
    if not should_write_paper_figure(relative_path, write_auxiliary_figures=write_auxiliary_figures):
        return None
    path = output_dir / relative_path
    write_text(path, svg_text)
    written.append(relpath(path))
    return path


def write_figure_curation_decision(output_dir: pathlib.Path) -> pathlib.Path:
    path = output_dir / "indexes/figure_curation_decision.csv"
    write_csv(
        path,
        ("asset", "decision", "slot", "claim", "reason", "next_action"),
        FIGURE_CURATION_DECISION_ROWS,
    )
    return path


def display_ke6_label(value: str) -> str:
    return KE6_DISPLAY_LABEL.get(value, value.replace("_", " "))


def display_axis_label(label: str) -> str:
    label_map = {
        "MiB/s": "吞吐 (MiB/s)",
        "us": "微秒",
        "seconds": "秒",
        "ms": "毫秒",
        "alpha_pct": "工作集比例 α (%)",
        "delay_ms": "后端附加延迟 (ms)",
        "stage_length_minutes": "阶段长度 (min)",
        "elapsed_hours": "运行时间 (h)",
        "fsync_interval_ops": "同步间隔 (每 N 次操作)",
        "working_set_mib": "工作集大小 (MiB)",
    }
    return label_map.get(label, label)


def format_bytes_label(value: int) -> str:
    for unit_bytes, unit_name in ((1024 * 1024 * 1024, "1GiB"), (1024 * 1024, "MiB"), (1024, "KiB")):
        if value >= unit_bytes and value % unit_bytes == 0:
            quotient = value // unit_bytes
            if unit_name == "1GiB":
                return f"{quotient}GiB"
            return f"{quotient}{unit_name}"
    return f"{value}B"


def format_svg_number(value: float) -> str:
    abs_value = abs(value)
    if abs_value == 0:
        return "0"
    if abs_value >= 100:
        return f"{value:.1f}"
    if abs_value >= 1:
        return f"{value:.2f}"
    if abs_value >= 0.1:
        return f"{value:.2f}"
    if abs_value >= 0.001:
        return f"{value:.4f}"
    return f"{value:.6f}".rstrip("0").rstrip(".")


def format_svg_signed_number(value: float) -> str:
    if abs(value) < 1e-9:
        return "0"
    return format_svg_number(value)


def estimate_svg_text_width(text: Any, font_size: float) -> float:
    content = str(text)
    if not content:
        return 0.0
    ascii_count = sum(1 for ch in content if ord(ch) < 128)
    non_ascii_count = len(content) - ascii_count
    return ascii_count * font_size * 0.58 + non_ascii_count * font_size * 0.92


def wrap_svg_text(text: Any, max_width: float, font_size: float) -> List[str]:
    content = str(text).strip()
    if not content:
        return [""]
    if estimate_svg_text_width(content, font_size) <= max_width:
        return [content]

    separators = ("_", "/", "-", " ")
    tokens: List[str] = []
    current = ""
    for ch in content:
        current += ch
        if ch in separators:
            tokens.append(current)
            current = ""
    if current:
        tokens.append(current)
    if len(tokens) <= 1:
        tokens = list(content)

    lines: List[str] = []
    current_line = ""
    for token in tokens:
        candidate = f"{current_line}{token}"
        if current_line and estimate_svg_text_width(candidate, font_size) > max_width:
            lines.append(current_line.rstrip())
            current_line = token.lstrip()
            continue
        current_line = candidate
    if current_line:
        lines.append(current_line.rstrip())
    return lines or [content]


def append_wrapped_svg_text(lines: List[str],
                            *,
                            x: float,
                            y: float,
                            text: Any,
                            max_width: float,
                            font_size: float,
                            font_family: str,
                            anchor: str = "start",
                            fill: Optional[str] = None,
                            line_gap: Optional[float] = None) -> int:
    wrapped = wrap_svg_text(text, max_width, font_size)
    gap = line_gap if line_gap is not None else font_size * 1.35
    fill_attr = f' fill="{fill}"' if fill is not None else ""
    anchor_attr = "" if anchor == "start" else f' text-anchor="{anchor}"'
    for idx, line in enumerate(wrapped):
        lines.append(
            f'<text x="{x:.1f}" y="{y + idx * gap:.1f}"{anchor_attr} font-size="{font_size:.0f}" '
            f'font-family="{font_family}"{fill_attr}>{svg_escape(line)}</text>'
        )
    return len(wrapped)


def _hex_to_monochrome(match: re.Match[str]) -> str:
    raw = match.group(0)
    if raw.startswith("#") and len(raw) == 4:
        r = int(raw[1] * 2, 16)
        g = int(raw[2] * 2, 16)
        b = int(raw[3] * 2, 16)
    else:
        r = int(raw[1:3], 16)
        g = int(raw[3:5], 16)
        b = int(raw[5:7], 16)
    gray = round(0.2126 * r + 0.7152 * g + 0.0722 * b)
    if gray >= 250:
        gray = 255
    elif gray <= 8:
        gray = 0
    return f"#{gray:02x}{gray:02x}{gray:02x}"


def _hex_to_print_black_white(match: re.Match[str]) -> str:
    raw = match.group(0)
    if raw.startswith("#") and len(raw) == 4:
        r = int(raw[1] * 2, 16)
        g = int(raw[2] * 2, 16)
        b = int(raw[3] * 2, 16)
    else:
        r = int(raw[1:3], 16)
        g = int(raw[3:5], 16)
        b = int(raw[5:7], 16)
    gray = round(0.2126 * r + 0.7152 * g + 0.0722 * b)
    return "#ffffff" if gray >= 210 else "#000000"


def monochrome_svg(svg_text: str) -> str:
    return re.sub(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b", _hex_to_monochrome, svg_text)


def black_white_svg(svg_text: str) -> str:
    svg_text = re.sub(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b", _hex_to_print_black_white, svg_text)

    def rgb_to_print_black_white(match: re.Match[str]) -> str:
        r = int(match.group(1))
        g = int(match.group(2))
        b = int(match.group(3))
        gray = round(0.2126 * r + 0.7152 * g + 0.0722 * b)
        return "#ffffff" if gray >= 210 else "#000000"

    return re.sub(
        r"rgb\(\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*\)",
        rgb_to_print_black_white,
        svg_text,
    )


def force_svg_strokes_black(svg_text: str) -> str:
    return re.sub(r'\bstroke="(?!none\b)[^"]+"', 'stroke="#000000"', svg_text)


def svg_uses_only_monochrome_palette(svg_text: str) -> bool:
    for raw in re.findall(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b", svg_text):
        if len(raw) == 4:
            r = int(raw[1] * 2, 16)
            g = int(raw[2] * 2, 16)
            b = int(raw[3] * 2, 16)
        else:
            r = int(raw[1:3], 16)
            g = int(raw[3:5], 16)
            b = int(raw[5:7], 16)
        if not (abs(r - g) <= 1 and abs(g - b) <= 1):
            return False
    return True


def enlarge_svg_fonts(svg_text: str, *, min_font_size: float = 14.0, scale: float = 1.25) -> str:
    def replace(match: re.Match[str]) -> str:
        value = float(match.group(1))
        next_value = max(min_font_size, value * scale)
        return f'font-size="{format_svg_number(next_value)}"'

    return re.sub(r'font-size="([0-9]+(?:\.[0-9]+)?)"', replace, svg_text)


def force_svg_text_black(svg_text: str) -> str:
    fill_attr_re = re.compile(r'(?<![-:\w])fill="[^"]+"')

    def set_text_fill(tag: str, fill: str) -> str:
        if fill_attr_re.search(tag):
            return fill_attr_re.sub(f'fill="{fill}"', tag)
        return tag[:-1] + f' fill="{fill}">'

    def replace(match: re.Match[str]) -> str:
        tag = match.group(0)
        if re.search(r'\bdata-print-fill="white"', tag):
            return set_text_fill(tag, "#ffffff")
        return set_text_fill(tag, "#000000")

    return re.sub(r'<text\b[^>]*>', replace, svg_text)


def ensure_svg_text_font_family(svg_text: str, font_family: str = BODY_FONT_FAMILY) -> str:
    def replace(match: re.Match[str]) -> str:
        tag = match.group(0)
        if re.search(r'\bfont-family="[^"]*"', tag):
            return re.sub(r'\bfont-family="[^"]*"', f'font-family="{font_family}"', tag, count=1)
        return tag[:-1] + f' font-family="{font_family}">'

    return re.sub(r'<text\b[^>]*>', replace, svg_text)


def remove_svg_opacity(svg_text: str) -> str:
    return re.sub(r'\s(?:opacity|fill-opacity|stroke-opacity)="[^"]*"', "", svg_text)


def enforce_svg_min_stroke_width(svg_text: str, *, min_width: float = 2.0) -> str:
    min_text = format_svg_number(min_width)

    def replace_width(match: re.Match[str]) -> str:
        value = float(match.group(1))
        return f'stroke-width="{format_svg_number(max(value, min_width))}"'

    svg_text = re.sub(r'stroke-width="([0-9]+(?:\.[0-9]+)?)"', replace_width, svg_text)

    def add_width(match: re.Match[str]) -> str:
        tag = match.group(0)
        if re.search(r'\bstroke-width="[^"]+"', tag):
            return tag
        insertion = f' stroke-width="{min_text}"'
        if tag.endswith("/>"):
            return tag[:-2] + insertion + "/>"
        return tag[:-1] + insertion + ">"

    return re.sub(
        r'<(?:line|path|rect|circle|ellipse|polyline|polygon)\b(?=[^>]*\bstroke="(?!none\b)[^"]+")[^>]*>',
        add_width,
        svg_text,
    )


def _append_bbox(bboxes: List[Tuple[float, float, float, float]],
                 x0: Optional[float],
                 y0: Optional[float],
                 x1: Optional[float],
                 y1: Optional[float]) -> None:
    if None in (x0, y0, x1, y1):
        return
    assert x0 is not None and y0 is not None and x1 is not None and y1 is not None
    if not all(math.isfinite(value) for value in (x0, y0, x1, y1)):
        return
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    bboxes.append((x0, y0, x1, y1))


def _svg_attr(tag: str, name: str) -> Optional[float]:
    match = re.search(rf'{name}="(-?[0-9]+(?:\.[0-9]+)?)"', tag)
    if not match:
        return None
    return float(match.group(1))


def _svg_root_viewbox(svg_text: str) -> Optional[Tuple[float, float, float, float]]:
    match = re.search(r'<svg\b[^>]*\bviewBox="([^"]+)"', svg_text)
    if not match:
        return None
    values = [float(value) for value in re.findall(r"-?[0-9]+(?:\.[0-9]+)?", match.group(1))]
    if len(values) != 4:
        return None
    return (values[0], values[1], values[2], values[3])


def _svg_rect_is_canvas_background(tag: str, root_viewbox: Optional[Tuple[float, float, float, float]]) -> bool:
    if 'width="100%"' in tag or 'height="100%"' in tag:
        return True
    fill_match = re.search(r'\bfill="([^"]+)"', tag)
    if not fill_match or fill_match.group(1).lower() not in ("#ffffff", "#fff"):
        return False
    if root_viewbox is None:
        return False
    x = _svg_attr(tag, "x") or 0.0
    y = _svg_attr(tag, "y") or 0.0
    w = _svg_attr(tag, "width")
    h = _svg_attr(tag, "height")
    if w is None or h is None:
        return False
    vx, vy, vw, vh = root_viewbox
    return (
        abs(x - vx) <= 0.05
        and abs(y - vy) <= 0.05
        and abs(w - vw) <= 0.05
        and abs(h - vh) <= 0.05
    )


def _svg_points_bbox(raw_points: str) -> Optional[Tuple[float, float, float, float]]:
    values = [
        float(value)
        for value in re.findall(r"-?[0-9]+(?:\.[0-9]+)?", raw_points)
    ]
    if len(values) < 2:
        return None
    xs = values[0::2]
    ys = values[1::2]
    return (min(xs), min(ys), max(xs), max(ys))


def _path_numeric_bbox(path_d: str) -> Optional[Tuple[float, float, float, float]]:
    values = [
        float(value)
        for value in re.findall(r"-?[0-9]+(?:\.[0-9]+)?", path_d)
    ]
    if len(values) < 2:
        return None
    xs = values[0::2]
    ys = values[1::2]
    return (min(xs), min(ys), max(xs), max(ys))


def estimate_svg_content_bbox(svg_text: str) -> Optional[Tuple[float, float, float, float]]:
    bboxes: List[Tuple[float, float, float, float]] = []
    root_viewbox = _svg_root_viewbox(svg_text)
    for match in re.finditer(r"<(rect|line|circle|ellipse|text|path|polyline|polygon)\b[^>]*>", svg_text):
        tag = match.group(0)
        name = match.group(1)
        if name == "rect":
            if _svg_rect_is_canvas_background(tag, root_viewbox):
                continue
            x = _svg_attr(tag, "x") or 0.0
            y = _svg_attr(tag, "y") or 0.0
            w = _svg_attr(tag, "width")
            h = _svg_attr(tag, "height")
            if w is None or h is None:
                continue
            _append_bbox(bboxes, x, y, x + w, y + h)
        elif name == "line":
            _append_bbox(bboxes, _svg_attr(tag, "x1"), _svg_attr(tag, "y1"), _svg_attr(tag, "x2"), _svg_attr(tag, "y2"))
        elif name == "circle":
            cx = _svg_attr(tag, "cx")
            cy = _svg_attr(tag, "cy")
            r = _svg_attr(tag, "r") or 0.0
            if cx is not None and cy is not None:
                _append_bbox(bboxes, cx - r, cy - r, cx + r, cy + r)
        elif name == "ellipse":
            cx = _svg_attr(tag, "cx")
            cy = _svg_attr(tag, "cy")
            rx = _svg_attr(tag, "rx") or 0.0
            ry = _svg_attr(tag, "ry") or 0.0
            if cx is not None and cy is not None:
                _append_bbox(bboxes, cx - rx, cy - ry, cx + rx, cy + ry)
        elif name == "text":
            x = _svg_attr(tag, "x")
            y = _svg_attr(tag, "y")
            if x is None or y is None:
                continue
            font_size = _svg_attr(tag, "font-size") or 12.0
            end = svg_text.find("</text>", match.end())
            text_content = ""
            if end >= 0:
                text_content = re.sub(r"<[^>]+>", "", svg_text[match.end():end])
            width = max(font_size * 1.2, estimate_svg_text_width(text_content, font_size))
            anchor = re.search(r'text-anchor="([^"]+)"', tag)
            if anchor and anchor.group(1) == "middle":
                x0 = x - width / 2.0
                x1 = x + width / 2.0
            elif anchor and anchor.group(1) == "end":
                x0 = x - width
                x1 = x
            else:
                x0 = x
                x1 = x + width
            _append_bbox(bboxes, x0, y - font_size, x1, y + font_size * 0.35)
        elif name in ("polyline", "polygon"):
            points_match = re.search(r'points="([^"]+)"', tag)
            if points_match:
                bbox = _svg_points_bbox(points_match.group(1))
                if bbox:
                    bboxes.append(bbox)
        elif name == "path":
            path_match = re.search(r'd="([^"]+)"', tag)
            if path_match:
                bbox = _path_numeric_bbox(path_match.group(1))
                if bbox:
                    bboxes.append(bbox)
    if not bboxes:
        return None
    return (
        min(item[0] for item in bboxes),
        min(item[1] for item in bboxes),
        max(item[2] for item in bboxes),
        max(item[3] for item in bboxes),
    )


def compact_svg_canvas(svg_text: str, *, padding: float = 18.0) -> str:
    bbox = estimate_svg_content_bbox(svg_text)
    if bbox is None:
        return svg_text
    x0, y0, x1, y1 = bbox
    x0 -= padding
    y0 -= padding
    x1 += padding
    y1 += padding
    width = max(1.0, x1 - x0)
    height = max(1.0, y1 - y0)
    width_text = format_svg_number(width)
    height_text = format_svg_number(height)
    view_box_text = " ".join(format_svg_number(value) for value in (x0, y0, width, height))
    svg_text = re.sub(r'\bwidth="[^"]+"', f'width="{width_text}"', svg_text, count=1)
    svg_text = re.sub(r'\bheight="[^"]+"', f'height="{height_text}"', svg_text, count=1)
    if re.search(r'\bviewBox="[^"]+"', svg_text):
        svg_text = re.sub(r'\bviewBox="[^"]+"', f'viewBox="{view_box_text}"', svg_text, count=1)
    else:
        svg_text = svg_text.replace("<svg ", f'<svg viewBox="{view_box_text}" ', 1)
    background = (
        f'<rect x="{format_svg_number(x0)}" y="{format_svg_number(y0)}" '
        f'width="{width_text}" height="{height_text}" fill="#ffffff"/>'
    )
    svg_text = re.sub(
        r'<rect\s+width="100%"\s+height="100%"\s+fill="[^"]+"\s*/>',
        background,
        svg_text,
        count=1,
    )
    return svg_text


def postprocess_svg_for_print(svg_text: str) -> str:
    svg_text = black_white_svg(svg_text)
    svg_text = enlarge_svg_fonts(svg_text)
    svg_text = ensure_svg_text_font_family(svg_text)
    svg_text = force_svg_text_black(svg_text)
    svg_text = force_svg_strokes_black(svg_text)
    svg_text = remove_svg_opacity(svg_text)
    svg_text = enforce_svg_min_stroke_width(svg_text)
    svg_text = compact_svg_canvas(svg_text)
    return svg_text


def postprocess_svg_for_presentation(svg_text: str) -> str:
    svg_text = enlarge_svg_fonts(svg_text)
    svg_text = ensure_svg_text_font_family(svg_text)
    svg_text = force_svg_text_black(svg_text)
    svg_text = compact_svg_canvas(svg_text)
    return svg_text


def resolve_output_file_reference(output_dir: pathlib.Path, reference: Any) -> pathlib.Path:
    path = pathlib.Path(str(reference))
    if path.is_absolute():
        return path
    output_candidate = output_dir / path
    if output_candidate.exists():
        return output_candidate
    return REPO_ROOT / path


def postprocess_bundle_svgs_for_print(output_dir: pathlib.Path,
                                      figure_paths: Optional[Sequence[Any]] = None) -> List[str]:
    presentation_color_figures = {"f4_api_k_distribution_density.svg"}
    processed: List[str] = []
    if figure_paths is None:
        paths = sorted((output_dir / "figures").glob("*.svg"))
    else:
        seen: set[pathlib.Path] = set()
        paths = []
        for reference in figure_paths:
            path = resolve_output_file_reference(output_dir, reference)
            if path.suffix.lower() != ".svg" or not path.is_file():
                continue
            try:
                path.resolve().relative_to(output_dir.resolve())
            except ValueError:
                continue
            if path in seen:
                continue
            seen.add(path)
            paths.append(path)
        paths.sort()
    for path in paths:
        original = path.read_text(encoding="utf-8")
        if path.name in presentation_color_figures:
            rendered = postprocess_svg_for_presentation(original)
        else:
            rendered = postprocess_svg_for_print(original)
        if rendered != original:
            path.write_text(rendered, encoding="utf-8")
        processed.append(relpath(path))
    return processed


def optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    return float(value)


def first_non_none_float(*values: Any) -> Optional[float]:
    for value in values:
        parsed = optional_float(value)
        if parsed is not None:
            return parsed
    return None


def optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    return int(float(value))


def read_env_key(path: pathlib.Path, key: str) -> str:
    if not path.is_file():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    return ""


def format_num(value: Optional[float], digits: int = 3) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}"


def format_pct(value: Optional[float], digits: int = 3) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}"


def first_non_empty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def resolve_artifact_path(raw_path: Any, *, base_dir: pathlib.Path) -> pathlib.Path:
    path = pathlib.Path(str(raw_path or "").strip())
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    return path


def resolve_run_artifact_path(raw_path: Any, *, run_dir: pathlib.Path, fallback_subdir: str = "") -> pathlib.Path:
    text = str(raw_path or "").strip()
    if not text:
        return pathlib.Path()
    path = pathlib.Path(text)
    candidates = []
    if path.is_absolute():
        candidates.append(path)
    else:
        candidates.append((run_dir / path).resolve())
    if fallback_subdir and path.name:
        candidates.append(run_dir / fallback_subdir / path.name)
    if path.name:
        candidates.append(run_dir / path.name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def stats_summary(values: Sequence[float]) -> Dict[str, float]:
    count = len(values)
    mean_value = fmean(values)
    std = 0.0 if count < 2 else stdev(values)
    ci95 = 0.0 if count < 2 else (1.96 * std / math.sqrt(count))
    return {
        "count": float(count),
        "mean": mean_value,
        "stddev": std,
        "ci95_half_width": ci95,
        "ci95_lower": mean_value - ci95,
        "ci95_upper": mean_value + ci95,
    }


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def welch_t_test_pvalue(sample_a: Sequence[float], sample_b: Sequence[float]) -> Optional[float]:
    if len(sample_a) < 2 or len(sample_b) < 2:
        return None
    mean_a = fmean(sample_a)
    mean_b = fmean(sample_b)
    std_a = stdev(sample_a)
    std_b = stdev(sample_b)
    var_a = std_a ** 2
    var_b = std_b ** 2
    denom = math.sqrt((var_a / len(sample_a)) + (var_b / len(sample_b)))
    if denom == 0.0:
        return 1.0 if mean_a == mean_b else 0.0
    t_stat = (mean_a - mean_b) / denom
    # Use normal approximation to keep the script self-contained.
    return max(0.0, min(1.0, 2.0 * (1.0 - normal_cdf(abs(t_stat)))))


def significance_note_from_pvalue(pvalue: Optional[float]) -> str:
    if pvalue is None:
        return "insufficient_sample_for_pvalue"
    if pvalue < 0.001:
        return "p_lt_0.001"
    if pvalue < 0.01:
        return "p_lt_0.01"
    if pvalue < 0.05:
        return "p_lt_0.05"
    return "p_ge_0.05"


def cohen_d_from_samples(sample_a: Sequence[float], sample_b: Sequence[float]) -> Optional[float]:
    if len(sample_a) < 2 or len(sample_b) < 2:
        return None
    mean_a = fmean(sample_a)
    mean_b = fmean(sample_b)
    std_a = stdev(sample_a)
    std_b = stdev(sample_b)
    pooled_var_num = ((len(sample_a) - 1) * (std_a ** 2)) + ((len(sample_b) - 1) * (std_b ** 2))
    pooled_var_den = len(sample_a) + len(sample_b) - 2
    if pooled_var_den <= 0:
        return None
    pooled_std = math.sqrt(pooled_var_num / pooled_var_den) if pooled_var_num > 0 else 0.0
    if pooled_std <= 0:
        return None
    return (mean_b - mean_a) / pooled_std


def effect_size_interpretation(effect_size: Optional[float]) -> str:
    if effect_size is None:
        return "insufficient_samples"
    magnitude = abs(effect_size)
    if magnitude < 0.2:
        return "negligible"
    if magnitude < 0.5:
        return "small"
    if magnitude < 0.8:
        return "medium"
    return "large"


def ci_overlap_ratio(
    lower_a: Optional[float],
    upper_a: Optional[float],
    lower_b: Optional[float],
    upper_b: Optional[float],
) -> Optional[float]:
    if None in (lower_a, upper_a, lower_b, upper_b):
        return None
    low = max(float(lower_a), float(lower_b))
    high = min(float(upper_a), float(upper_b))
    if high <= low:
        return 0.0
    union_low = min(float(lower_a), float(lower_b))
    union_high = max(float(upper_a), float(upper_b))
    if union_high <= union_low:
        return None
    return (high - low) / (union_high - union_low)


def shell_output(cmd: Sequence[str]) -> str:
    return subprocess.check_output(cmd, cwd=str(REPO_ROOT), text=True).strip()


def collect_t1_rows() -> List[Tuple[str, str, str]]:
    cpu_model = shell_output(["bash", "-lc", "lscpu | sed -n 's/^Model name:[[:space:]]*//p' | head -n1"])
    cpu_logical = shell_output(["bash", "-lc", "lscpu | sed -n 's/^CPU(s):[[:space:]]*//p' | head -n1"])
    cpu_cores = shell_output(["bash", "-lc", "lscpu | sed -n 's/^Core(s) per socket:[[:space:]]*//p' | head -n1"])
    sockets = shell_output(["bash", "-lc", "lscpu | sed -n 's/^Socket(s):[[:space:]]*//p' | head -n1"])
    mem_line = shell_output(["bash", "-lc", "free -h | awk '/^Mem:/ {print $2 \" RAM, \"} /^Swap:/ {print $2 \" swap\"}' | paste -sd '' -"])
    disk_line = shell_output(["bash", "-lc", "df -Th /home | awk 'NR==2 {print $1 \", \" $2 \", total=\" $3 \", avail=\" $5 \", mount=\" $7}'"])
    linux_line = shell_output(["uname", "-a"])
    gpp_line = shell_output(["bash", "-lc", "g++ --version | head -n1"])
    cmake_line = shell_output(["bash", "-lc", "cmake --version | head -n1 | sed 's/cmake version //'"])

    env_lines: Dict[str, str] = {}
    tachyon_env = (REPO_ROOT / "tachyon.env").read_text(encoding="utf-8")
    for raw in tachyon_env.splitlines():
        raw = raw.strip()
        if not raw.startswith("export "):
            continue
        key, _, value = raw[len("export "):].partition("=")
        env_lines[key.strip()] = value.strip().strip('"')

    part_size = "8388608"
    upload_parallelism = "10"
    page_size = env_lines.get("TACHYON_PAGE_SIZE", "4194304")
    pool_size = env_lines.get("TACHYON_POOL_SIZE", "1073741824")
    backend_kind = env_lines.get("LT2_BACKEND_KIND", "localstack_s3")
    backpressure_high = "high=216 pages, low=178 pages"

    return [
        ("CPU 型号/核数", f"{cpu_model}; {cpu_logical} logical CPUs; {cpu_cores} cores/socket; {sockets} socket(s)", "lscpu"),
        ("内存", mem_line, "free -h"),
        ("磁盘/文件系统", disk_line, "df -Th /home"),
        ("对象存储后端类型/版本", f"{backend_kind}; endpoint={env_lines.get('S3_ENDPOINT', '')}; bucket={env_lines.get('S3_BUCKET', 'tachyon-data')}", "tachyon.env"),
        ("网络环境", "单机 loopback，本地 S3 兼容服务", "tachyon.env"),
        ("Linux 版本", linux_line, "uname -a"),
        ("编译器/运行时版本", f"{gpp_line}; CMake {cmake_line}", "g++ --version; cmake --version"),
        ("页大小", page_size, "tachyon.env"),
        ("页池容量", pool_size, "tachyon.env"),
        ("对象分段大小", f"{part_size} (8 MiB)", "worker logs"),
        ("后台并发度", upload_parallelism, "worker runtime config"),
        ("背压阈值", backpressure_high, "worker runtime config"),
    ]


def collect_t2_rows() -> List[Tuple[str, str, str, str, str, str, str, str, str, str]]:
    return [
        ("顺序大文件读写", "run_thesis_final_suite.py:sequential", "512 MiB", "1", "写满后顺序读回", "64 KiB", "1", "无周期 fsync", "3", "thesis 主结果"),
        ("随机 64 KiB 写", "run_thesis_final_suite.py:random64k", "512 MiB", "1", "随机写后读回", "64 KiB", "1", "无周期 fsync", "3", "thesis 主结果"),
        ("混合 I/O", "run_thesis_final_suite.py:mixed", "512 MiB", "1", "25% 读 / 75% 写", "64 KiB", "1", "无周期 fsync", "3", "thesis 主结果"),
        ("CFITSIO trace replay", "run_thesis_final_suite.py:w3_cfitsio_trace", "trace 驱动", "1", "按 trace 重放", "trace 粒度", "1", "trace 驱动", "3", "thesis 主结果"),
        ("CFITSIO create", "run_cfitsio_suite.py:create", "64 MiB", "1", "以写为主", "64 KiB", "1", "close-only", "1 x 3 measured samples", "W4"),
        ("CFITSIO update", "run_cfitsio_suite.py:update", "64 MiB", "1", "1024 次 4 KiB 覆盖写", "4 KiB", "1", "close-only", "1 x 3 measured samples", "W4"),
        ("FITS 真实流水线", "run_fits_real_world_suite.py:pipeline_transform", "512 MiB image", "2", "读源图并写转换图", "按行，约 64 KiB", "1", "flush_interval_rows=0", "3", "real-world 主结果"),
    ]


CHAPTER5_API_ORDER: Sequence[str] = (
    "open",
    "read",
    "write",
    "lseek",
    "fstat",
    "fsync",
    "close",
    "fdatasync",
    "unlink",
)
CHAPTER5_API_K_DISTRIBUTION_REQUIRED_APIS: Sequence[str] = (
    "open",
    "read",
    "write",
    "lseek",
    "fstat",
    "close",
    "unlink",
)
CHAPTER5_BACKEND_ORDER: Sequence[str] = ("native_posix", "shm_only", "tachyon")
API_K_VECTOR_APIS: Sequence[str] = (
    "open",
    "open64",
    "read",
    "write",
    "lseek",
    "lseek64",
    "close",
    "fsync",
    "fdatasync",
    "unlink",
    "unlinkat",
    "remove",
    "access",
    "fstat",
    "fstat64",
    "stat",
)
API_K_VECTOR_FORMAL_CASES: Sequence[str] = (
    "write",
    "read",
    "lseek",
    "lseek64",
    "fstat",
    "fstat64",
    "fsync",
    "fdatasync",
    "open_only",
    "open64_only",
    "close_only",
    "stat",
    "access",
    "unlink",
    "unlinkat",
    "remove",
    "write_lseek_alternating",
)


def _formal_api_k_vector_reason(run_dir: pathlib.Path) -> str:
    summary = safe_load_json(run_dir / "fit_summary.json")
    if not summary:
        return "missing fit_summary.json"
    if int(summary.get("iterations") or 0) < 10000:
        return "iterations below formal threshold"
    if int(summary.get("bytes_per_op") or 0) != 4096:
        return "bytes_per_op must be 4096"
    if int(summary.get("alignment_bytes") or 0) != 4096:
        return "alignment_bytes must be 4096"
    if str(summary.get("warmup_mode") or "") != "logical_4k":
        return "warmup_mode must be logical_4k"
    if bool(summary.get("collect_latency_samples")):
        return "per-operation latency sampling was enabled"
    build_type_reason = benchmark_provenance.paper_build_type_reason(str(summary.get("build_type") or ""))
    if build_type_reason:
        return build_type_reason
    if set(summary.get("backends") or []) != {"native_posix", "shm_only"}:
        return "backends must be native_posix and shm_only"
    if set(summary.get("cases") or []) != set(API_K_VECTOR_FORMAL_CASES):
        return "case set is incomplete"
    if str((summary.get("cpu_governors") or {}).get("governor_warning") or ""):
        return "cpu governor warning present"
    fits = summary.get("fits")
    if not isinstance(fits, dict):
        return "missing fits"
    for backend in ("native_posix", "shm_only"):
        fit = fits.get(backend)
        if not isinstance(fit, dict):
            return f"missing fit for {backend}"
        if int(fit.get("rank") or 0) < len(API_K_VECTOR_APIS):
            return f"rank below {len(API_K_VECTOR_APIS)} for {backend}"
        if int(fit.get("columns") or 0) != len(API_K_VECTOR_APIS):
            return f"column count mismatch for {backend}"
    k_rows = safe_read_csv_rows(run_dir / "k_vector.csv")
    expected = {(backend, api) for backend in ("native_posix", "shm_only") for api in API_K_VECTOR_APIS}
    observed = {
        (str(row.get("backend") or "").strip(), str(row.get("api") or "").strip())
        for row in k_rows
        if str(row.get("backend") or "").strip() in ("native_posix", "shm_only")
    }
    if expected - observed:
        return "k_vector.csv missing backend/API rows"
    return ""


def is_formal_api_k_vector_run(run_dir: pathlib.Path) -> bool:
    return _formal_api_k_vector_reason(run_dir) == ""


def discover_api_k_vector_runs(search_root: pathlib.Path = BENCH_RUNS_ROOT) -> List[pathlib.Path]:
    if not search_root.exists():
        return []
    candidates = [path.parent for path in search_root.rglob("k_vector.csv")]
    unique: Dict[pathlib.Path, pathlib.Path] = {candidate.resolve(): candidate for candidate in candidates}
    return sorted(unique.values(), key=lambda path: (file_mtime(path / "k_vector.csv"), str(path)), reverse=True)


def discover_formal_api_k_vector_runs(search_root: pathlib.Path = BENCH_RUNS_ROOT) -> List[pathlib.Path]:
    return [run_dir for run_dir in discover_api_k_vector_runs(search_root) if is_formal_api_k_vector_run(run_dir)]


def _formal_api_k_distribution_reason(run_dir: pathlib.Path) -> str:
    summary = safe_load_json(run_dir / "fit_summary.json")
    if not summary:
        return "missing fit_summary.json"
    if str(summary.get("distribution_method") or "") != "batch_linear_fit":
        return "distribution_method must be batch_linear_fit"
    if str(summary.get("k_estimator") or "") != "per_repeat_nnls":
        return "k_estimator must be per_repeat_nnls"
    if int(summary.get("bytes_per_op") or 0) != 4096:
        return "bytes_per_op must be 4096"
    if int(summary.get("alignment_bytes") or 0) != 4096:
        return "alignment_bytes must be 4096"
    batch_sizes = [int(value) for value in (summary.get("batch_sizes") or []) if int(value) > 0]
    if len(batch_sizes) < 3 or min(batch_sizes) < 1000:
        return "batch_sizes must include at least three values and min >= 1000"
    if int(summary.get("repeats") or 0) < 30:
        return "repeats below formal threshold"
    if int(summary.get("tachyon_max_files") or 0) < 32768:
        return "tachyon_max_files below formal threshold"
    build_type_reason = benchmark_provenance.paper_build_type_reason(str(summary.get("build_type") or ""))
    if build_type_reason:
        return build_type_reason
    if str(summary.get("warmup_mode") or "") != "logical_4k":
        return "warmup_mode must be logical_4k"
    if bool(summary.get("collect_latency_samples")):
        return "per-operation latency sampling was enabled"
    if set(summary.get("backends") or []) != {"native_posix", "shm_only"}:
        return "backends must be native_posix and shm_only"
    if str((summary.get("cpu_governors") or {}).get("governor_warning") or ""):
        return "cpu governor warning present"
    rows = safe_read_csv_rows(run_dir / "k_distribution.csv")
    if not rows:
        return "missing k_distribution.csv rows"
    repeat_counts: Dict[Tuple[str, str], set[int]] = defaultdict(set)
    for row in rows:
        backend = str(row.get("backend") or "").strip()
        api = str(row.get("api") or "").strip()
        repeat_id = int(optional_float(row.get("repeat_id")) or 0)
        if backend in ("native_posix", "shm_only") and api in CHAPTER5_API_K_DISTRIBUTION_REQUIRED_APIS:
            if repeat_id > 0 and optional_float(row.get("k_us")) is not None:
                repeat_counts[(backend, api)].add(repeat_id)
    for backend in ("native_posix", "shm_only"):
        for api in CHAPTER5_API_K_DISTRIBUTION_REQUIRED_APIS:
            if len(repeat_counts[(backend, api)]) < 30:
                return f"k_distribution.csv has fewer than 30 repeats for {backend}/{api}"
    return ""


def is_formal_api_k_distribution_run(run_dir: pathlib.Path) -> bool:
    return _formal_api_k_distribution_reason(run_dir) == ""


def discover_api_k_distribution_runs(search_root: pathlib.Path = BENCH_RUNS_ROOT) -> List[pathlib.Path]:
    if not search_root.exists():
        return []
    candidates = [path.parent for path in search_root.rglob("k_distribution.csv")]
    unique: Dict[pathlib.Path, pathlib.Path] = {candidate.resolve(): candidate for candidate in candidates}
    return sorted(unique.values(), key=lambda path: (file_mtime(path / "k_distribution.csv"), str(path)), reverse=True)


def discover_formal_api_k_distribution_runs(search_root: pathlib.Path = BENCH_RUNS_ROOT) -> List[pathlib.Path]:
    return [run_dir for run_dir in discover_api_k_distribution_runs(search_root) if is_formal_api_k_distribution_run(run_dir)]


def build_chapter5_api_k_vector_rows(search_root: pathlib.Path = BENCH_RUNS_ROOT) -> List[Tuple[Any, ...]]:
    runs = discover_formal_api_k_vector_runs(search_root)
    if not runs:
        return []
    source_dir = runs[0]
    summary = safe_load_json(source_dir / "fit_summary.json")
    run_id = str(summary.get("run_id") or source_dir.name)
    warmup_mode = str(summary.get("warmup_mode") or "logical_4k")
    rows: List[Tuple[Any, ...]] = []
    for row in safe_read_csv_rows(source_dir / "k_vector.csv"):
        backend = str(row.get("backend") or "").strip()
        api = str(row.get("api") or "").strip()
        if backend not in ("native_posix", "shm_only") or api not in CHAPTER5_API_ORDER:
            continue
        k_us = optional_float(row.get("k_us"))
        if k_us is None:
            continue
        rows.append((backend, api, f"{k_us:.9f}", run_id, warmup_mode))
    return rows


def build_chapter5_api_k_distribution_rows(search_root: pathlib.Path = BENCH_RUNS_ROOT) -> List[Tuple[Any, ...]]:
    runs = discover_formal_api_k_distribution_runs(search_root)
    if not runs:
        return []
    source_dir = runs[0]
    summary = safe_load_json(source_dir / "fit_summary.json")
    run_id = str(summary.get("run_id") or source_dir.name)
    warmup_mode = str(summary.get("warmup_mode") or "logical_4k")
    rows: List[Tuple[Any, ...]] = []
    for row in safe_read_csv_rows(source_dir / "k_distribution.csv"):
        backend = str(row.get("backend") or "").strip()
        api = str(row.get("api") or "").strip()
        if backend not in ("native_posix", "shm_only") or api not in CHAPTER5_API_ORDER:
            continue
        k_us = optional_float(row.get("k_us"))
        if k_us is None:
            continue
        rows.append(
            (
                backend,
                api,
                int(float(row.get("repeat_id") or 0)),
                f"{k_us:.9f}",
                run_id,
                warmup_mode,
            )
        )
    return rows


def _status_ok(row: Mapping[str, str]) -> bool:
    return str(row.get("status") or "ok").strip() in ("", "ok", "SUCCESS", "PASS")


def _sample_kind_ok(row: Mapping[str, str]) -> bool:
    return str(row.get("sample_kind") or "measured").strip() in ("", "measured")


def _intish(value: Any) -> int:
    parsed = optional_float(value)
    return 0 if parsed is None else int(round(parsed))


def _logical_api_count(row: Mapping[str, str], api_name: str) -> int:
    if api_name == "open":
        return _intish(row.get("strace_open_calls"))
    if api_name == "read":
        return _intish(row.get("strace_read_calls") or row.get("read_ops") or row.get("source_read_ops") or row.get("verify_sample_count"))
    if api_name == "write":
        return _intish(row.get("strace_write_calls") or row.get("write_ops") or row.get("source_write_ops") or row.get("data_write_ops"))
    if api_name == "lseek":
        return _intish(row.get("strace_seek_calls"))
    if api_name == "fstat":
        return _intish(row.get("strace_fstat_calls"))
    if api_name == "fsync":
        return _intish(row.get("strace_fsync_calls") or row.get("fsync_count") or row.get("flush_count"))
    if api_name == "close":
        close_calls = _intish(row.get("strace_close_calls"))
        if close_calls:
            return close_calls
        return 1 if optional_float(row.get("close_seconds")) is not None else 0
    if api_name == "fdatasync":
        return 0
    if api_name == "unlink":
        return _intish(row.get("strace_unlink_calls"))
    return 0


def _chapter5_result_rows_from_run(run_dir: pathlib.Path, *, suite: str) -> List[Dict[str, str]]:
    if not run_dir.is_dir():
        return []
    if suite == "thesis":
        return build_thesis_derived_rows(run_dir)
    if suite == "realworld":
        return build_realworld_derived_rows(run_dir)
    if suite == "w4":
        return build_w4_derived_rows(run_dir)
    return []


def build_chapter5_api_call_vector_rows(
    thesis_dir: pathlib.Path,
    realworld_dir: pathlib.Path,
    w4_dir: pathlib.Path,
) -> List[Tuple[Any, ...]]:
    grouped: Dict[Tuple[str, str], List[List[int]]] = {}
    for suite, run_dir in (("thesis", thesis_dir),):
        for row in _chapter5_result_rows_from_run(run_dir, suite=suite):
            if not _status_ok(row) or not _sample_kind_ok(row):
                continue
            workload = str(row.get("workload") or "").strip()
            backend = str(row.get("backend") or "").strip()
            if not workload or backend not in CHAPTER5_BACKEND_ORDER:
                continue
            counts = [_logical_api_count(row, api_name) for api_name in CHAPTER5_API_ORDER]
            total_ops = sum(counts)
            if total_ops <= 0:
                total_ops = _intish(row.get("op_count"))
            if total_ops <= 0:
                continue
            grouped.setdefault((workload, backend), []).append([*counts, total_ops])
    rows: List[Tuple[Any, ...]] = []
    for (workload, backend), samples in sorted(grouped.items()):
        medians: List[int] = []
        for index in range(len(CHAPTER5_API_ORDER) + 1):
            values = sorted(sample[index] for sample in samples)
            medians.append(values[len(values) // 2])
        rows.append((workload, backend, *medians))
    return rows


def _mean_rows_by_key(rows: Sequence[Mapping[str, str]],
                      key_fields: Sequence[str],
                      numeric_fields: Sequence[str]) -> List[Tuple[Tuple[str, ...], Dict[str, float]]]:
    grouped: Dict[Tuple[str, ...], Dict[str, List[float]]] = {}
    for row in rows:
        if not _status_ok(row) or not _sample_kind_ok(row):
            continue
        key = tuple(str(row.get(field) or "").strip() for field in key_fields)
        if any(not part for part in key):
            continue
        bucket = grouped.setdefault(key, {field: [] for field in numeric_fields})
        for field in numeric_fields:
            value = optional_float(row.get(field))
            if value is not None:
                bucket[field].append(value)
    result: List[Tuple[Tuple[str, ...], Dict[str, float]]] = []
    for key, values_by_field in sorted(grouped.items()):
        result.append(
            (
                key,
                {
                    field: fmean(values)
                    for field, values in values_by_field.items()
                    if values
                },
            )
        )
    return result


def build_chapter5_residual_breakdown_rows(
    thesis_dir: pathlib.Path,
    realworld_dir: pathlib.Path,
    w4_dir: pathlib.Path,
) -> List[Tuple[Any, ...]]:
    numeric_fields = (
        "elapsed_seconds",
        "write_seconds",
        "read_seconds",
        "barrier_seconds",
        "close_seconds",
        "sync_wait_seconds",
        "foreground_completion_seconds",
        "background_object_store_completion_seconds",
        "background_completion_after_foreground_seconds",
        "backend_drain_completion_seconds",
        "backend_drain_after_foreground_seconds",
        "object_putobject_calls",
        "object_upload_part_calls",
        "object_complete_multipart_calls",
    )
    rows: List[Tuple[Any, ...]] = []
    for suite, run_dir in (("thesis", thesis_dir),):
        source_rows = _chapter5_result_rows_from_run(run_dir, suite=suite)
        filtered_rows: List[Dict[str, str]] = []
        for row in source_rows:
            backend = str(row.get("backend") or "").strip()
            if backend == "tachyon":
                contract_status = str(row.get("completion_contract_status") or "").strip()
                background_done = optional_float(row.get("background_object_store_completion_seconds"))
                drain_after_foreground = optional_float(row.get("backend_drain_after_foreground_seconds"))
                if contract_status != "ok" or background_done is None or drain_after_foreground is None:
                    continue
            filtered_rows.append(dict(row))
        for (workload, backend), metrics in _mean_rows_by_key(filtered_rows, ("workload", "backend"), numeric_fields):
            rows.append(
                (
                    f"{suite}:{workload}",
                    backend,
                    format_num(metrics.get("elapsed_seconds"), 6),
                    format_num(metrics.get("write_seconds"), 6),
                    format_num(metrics.get("read_seconds"), 6),
                    format_num(metrics.get("barrier_seconds"), 6),
                    format_num(metrics.get("close_seconds"), 6),
                    format_num(metrics.get("sync_wait_seconds"), 6),
                    format_num(metrics.get("foreground_completion_seconds"), 6),
                    format_num(metrics.get("background_object_store_completion_seconds"), 6),
                    format_num(metrics.get("background_completion_after_foreground_seconds"), 6),
                    format_num(metrics.get("backend_drain_completion_seconds"), 6),
                    format_num(metrics.get("backend_drain_after_foreground_seconds"), 6),
                    "" if "object_putobject_calls" not in metrics else str(int(round(metrics["object_putobject_calls"]))),
                    "" if "object_upload_part_calls" not in metrics else str(int(round(metrics["object_upload_part_calls"]))),
                    "" if "object_complete_multipart_calls" not in metrics else str(int(round(metrics["object_complete_multipart_calls"]))),
                )
            )
    return rows


def svg_api_k_vector_figure(rows: Sequence[Tuple[Any, ...]]) -> str:
    api_order = [api for api in CHAPTER5_API_ORDER if any(str(row[1]) == api for row in rows)]
    if not rows or not api_order:
        return concept_canvas("前台接口返回成本", "缺少完整正式 k-vector run；请先运行 API k-vector microbench。", [])
    grouped: Dict[Tuple[str, str], float] = {}
    run_id = ""
    warmup_mode = ""
    for backend, api, k_us, item_run_id, item_warmup_mode in rows:
        grouped[(str(api), str(backend))] = float(k_us)
        run_id = run_id or str(item_run_id)
        warmup_mode = warmup_mode or str(item_warmup_mode)

    positive_values = [value for value in grouped.values() if value > 0.0]
    if positive_values:
        domain_min = 10.0 ** math.floor(math.log10(min(positive_values)))
        domain_max = 10.0 ** math.ceil(math.log10(max(positive_values)))
    else:
        domain_min = 0.001
        domain_max = 1.0
    if domain_max <= domain_min:
        domain_max = domain_min * 10.0
    log_min = math.log10(domain_min)
    log_max = math.log10(domain_max)

    def global_x_for(value: float) -> float:
        clamped = max(value, domain_min)
        return margin_l + ((math.log10(clamped) - log_min) / (log_max - log_min)) * plot_w

    def format_api_k_us(value: float) -> str:
        if value <= 0.0:
            return "0.000"
        if value < 10.0:
            return f"{value:.3f}"
        if value < 1000.0:
            return f"{value:.1f}"
        return f"{value:.0f}"

    def format_speedup(posix_value: float, shm_value: float) -> str:
        if shm_value <= 0.0:
            return "inf"
        return f"{posix_value / shm_value:.1f}x"

    def format_log_tick(value: float) -> str:
        if value >= 1.0:
            return str(int(round(value)))
        return f"{value:.3f}".rstrip("0").rstrip(".")

    tick_values = []
    tick_power_min = int(math.ceil(log_min))
    tick_power_max = int(math.floor(log_max))
    for power in range(tick_power_min, tick_power_max + 1):
        tick_values.append(10.0 ** power)
    if not tick_values:
        tick_values = [domain_min, domain_max]

    width = 1120
    row_h = 46
    height = 188 + len(api_order) * row_h
    margin_l = 120
    margin_t = 136
    plot_w = 560.0
    table_x = margin_l + plot_w + 64.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    append_svg_title_block(
        lines,
        width,
        "前台接口返回成本",
        subtitle="正式拟合均值；单位接口耗时 k (us/次)，全局对数坐标；fsync/fdatasync 不表示远端对象持久化完成",
    )
    axis_y = margin_t - 26.0
    lines.append(f'<line x1="{margin_l:.1f}" y1="{axis_y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{axis_y:.1f}" stroke="#111111" stroke-width="2"/>')
    for tick in tick_values:
        x = global_x_for(tick)
        tick_label = format_log_tick(tick)
        lines.append(f'<line x1="{x:.1f}" y1="{axis_y - 4.0:.1f}" x2="{x:.1f}" y2="{axis_y + 4.0:.1f}" stroke="#111111" stroke-width="2"/>')
        lines.append(f'<text x="{x:.1f}" y="{axis_y - 8.0:.1f}" text-anchor="middle" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="#111111">{tick_label}</text>')
    lines.append(f'<text x="{table_x:.1f}" y="{margin_t - 24:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}" font-weight="600">本地(us)</text>')
    lines.append(f'<text x="{table_x + 92:.1f}" y="{margin_t - 24:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}" font-weight="600">页池(us)</text>')
    lines.append(f'<text x="{table_x + 176:.1f}" y="{margin_t - 24:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}" font-weight="600">倍数</text>')
    point_styles = {"native_posix": "#111111", "shm_only": "#ffffff"}
    for index, api in enumerate(api_order):
        y = margin_t + index * row_h
        center_y = y + 14.0
        posix = grouped.get((api, "native_posix"), 0.0)
        shm = grouped.get((api, "shm_only"), 0.0)

        lines.append(f'<text x="{margin_l - 18:.1f}" y="{center_y + 4:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}" font-weight="600">{svg_escape(api)}</text>')
        lines.append(f'<line x1="{margin_l:.1f}" y1="{center_y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{center_y:.1f}" stroke="#111111" stroke-width="2" stroke-dasharray="2 8"/>')
        point_positions: List[Tuple[str, float]] = []
        for backend in ("native_posix", "shm_only"):
            value = grouped.get((api, backend), 0.0)
            point_positions.append((backend, global_x_for(value)))
        if len(point_positions) == 2:
            lines.append(f'<line x1="{point_positions[0][1]:.1f}" y1="{center_y:.1f}" x2="{point_positions[1][1]:.1f}" y2="{center_y:.1f}" stroke="#111111" stroke-width="2"/>')
        for backend, x in point_positions:
            fill = point_styles[backend]
            lines.append(f'<circle data-backend="{backend}" cx="{x:.1f}" cy="{center_y:.1f}" r="5" fill="{fill}" stroke="#111111" stroke-width="2"/>')
        lines.append(f'<text x="{table_x:.1f}" y="{center_y + 4.0:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{format_api_k_us(posix)}</text>')
        lines.append(f'<text x="{table_x + 92.0:.1f}" y="{center_y + 4.0:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{format_api_k_us(shm)}</text>')
        lines.append(f'<text x="{table_x + 176.0:.1f}" y="{center_y + 4.0:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{format_speedup(posix, shm)}</text>')
    legend_y = height - 28.0
    lines.append(f'<circle data-backend="native_posix" cx="{margin_l:.1f}" cy="{legend_y - 4.0:.1f}" r="5" fill="#111111" stroke="#111111" stroke-width="2"/>')
    lines.append(f'<text x="{margin_l + 14.0:.1f}" y="{legend_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">{display_backend_label("native_posix")}</text>')
    lines.append(f'<circle data-backend="shm_only" cx="{margin_l + 86.0:.1f}" cy="{legend_y - 4.0:.1f}" r="5" fill="#ffffff" stroke="#111111" stroke-width="2"/>')
    lines.append(f'<text x="{margin_l + 100.0:.1f}" y="{legend_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">{display_backend_label("shm_only")} 空心圆</text>')
    lines.append(f'<text x="{margin_l + 264.0:.1f}" y="{legend_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">同步接口的完整确认成本见同步等待与耗时分解图</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_api_k_distribution_ecdf_figure(rows: Sequence[Tuple[Any, ...]]) -> str:
    api_order = [api for api in CHAPTER5_API_ORDER if any(str(row[1]) == api for row in rows)]
    if not rows or not api_order:
        return concept_canvas("接口单位代价 ECDF", "缺少批量拟合 k distribution run。", [])
    grouped: Dict[Tuple[str, str], List[float]] = defaultdict(list)
    for backend, api, _repeat_id, k_us, _run_id, _warmup_mode in rows:
        grouped[(str(api), str(backend))].append(float(k_us))
    common_axis_apis = [api for api in api_order if api in F4_ECDF_COMMON_APIS][:6]
    common_values = [
        value
        for api in common_axis_apis
        for backend in ("native_posix", "shm_only")
        for value in filter_iqr_outliers(grouped.get((api, backend), []))
    ]
    common_max_x = max(common_values) if common_values else 1.0
    if common_max_x <= 0.0:
        common_max_x = 1.0

    width = 1120
    panel_h = 164
    height = 132 + len(api_order) * panel_h
    margin_l = 140
    margin_t = 108
    plot_w = 600.0
    plot_h = 90.0
    summary_x = margin_l + plot_w + 54.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    append_svg_title_block(
        lines,
        width,
        "接口单位代价分布",
        subtitle="批量拟合样本的经验 ECDF；按组剔除 IQR 离群点；前六个接口使用共同横轴且从 0 开始；unlink 使用对数横轴",
    )
    series_specs = (
        ("native_posix", "N", "#111111", ""),
        ("shm_only", "T", "#777777", ' stroke-dasharray="6 4"'),
    )
    for index, api in enumerate(api_order):
        y0 = margin_t + index * panel_h
        plot_top = y0 + 20.0
        plot_bottom = plot_top + plot_h
        filtered_grouped = {
            backend: filter_iqr_outliers(grouped.get((api, backend), []))
            for backend in ("native_posix", "shm_only")
        }
        values = [value for backend in ("native_posix", "shm_only") for value in filtered_grouped.get(backend, [])]
        use_log_x = api == "unlink"
        positive_min = max(0.001, min(values) if values else 0.001)
        if use_log_x:
            min_x = 0.0
            max_x = max(values) if values else 1.0
            if max_x <= positive_min:
                max_x = positive_min * 10.0
            log_min = math.log10(positive_min)
            log_max = math.log10(max_x)
            if log_max <= log_min:
                log_max = log_min + 1.0

            def x_for_value(value: float) -> float:
                if value <= 0.0:
                    return margin_l
                clamped = min(max(value, positive_min), max_x)
                # Reserve the left edge for the explicitly labelled zero origin.
                return margin_l + 36.0 + ((math.log10(clamped) - log_min) / (log_max - log_min)) * (plot_w - 36.0)

            x_ticks = (0.0, positive_min, 10 ** ((log_min + log_max) / 2.0), max_x)
        elif api in common_axis_apis:
            min_x = 0.0
            max_x = common_max_x
            if max_x <= min_x:
                max_x = 1.0

            def x_for_value(value: float) -> float:
                return margin_l + ((value - min_x) / (max_x - min_x)) * plot_w

            x_ticks = (0.0, max_x / 2.0, max_x)
        else:
            min_x = 0.0
            max_x = max(values) if values else 1.0
            if max_x <= min_x:
                max_x = 1.0

            def x_for_value(value: float) -> float:
                return margin_l + ((value - min_x) / (max_x - min_x)) * plot_w

            x_ticks = (0.0, max_x / 2.0, max_x)
        lines.append(f'<text x="28.0" y="{plot_top + plot_h / 2 + 4:.1f}" font-size="14" font-family="{BODY_FONT_FAMILY}" font-weight="600">{svg_escape(api)}</text>')
        lines.append(f'<text x="{margin_l:.1f}" y="{plot_top - 10.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">累计概率 F(k)</text>')
        for tick in range(3):
            p = tick / 2.0
            y = plot_bottom - p * plot_h
            lines.append(f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="#dddddd" stroke-width="1"/>')
            lines.append(f'<text x="{margin_l - 8:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{format_svg_number(p)}</text>')
        for tick_value in x_ticks:
            x = x_for_value(tick_value)
            lines.append(f'<line x1="{x:.1f}" y1="{plot_top:.1f}" x2="{x:.1f}" y2="{plot_bottom:.1f}" stroke="#eeeeee" stroke-width="1"/>')
            lines.append(f'<text x="{x:.1f}" y="{plot_bottom + 17.0:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{format_svg_number(tick_value)}</text>')
        lines.append(f'<line x1="{margin_l:.1f}" y1="{plot_bottom:.1f}" x2="{margin_l + plot_w:.1f}" y2="{plot_bottom:.1f}" stroke="#111111" stroke-width="1"/>')
        lines.append(f'<line x1="{margin_l:.1f}" y1="{plot_top:.1f}" x2="{margin_l:.1f}" y2="{plot_bottom:.1f}" stroke="#111111" stroke-width="1"/>')
        for backend, _mechanism_label, color, dash in series_specs:
            series = sorted(filtered_grouped.get(backend, []))
            if not series:
                continue
            path_cmd = empirical_ecdf_svg_path_with_mapper(
                series,
                x_for=x_for_value,
                plot_top=plot_top,
                plot_bottom=plot_bottom,
            )
            lines.append(f'<path d="{path_cmd}" fill="none" stroke="{color}" stroke-width="2"{dash}/>')
            median = series[len(series) // 2]
            label_y = plot_top + 26.0 + 30.0 * (0 if backend == "native_posix" else 1)
            lines.append(f'<line x1="{summary_x:.1f}" y1="{label_y - 4.0:.1f}" x2="{summary_x + 24.0:.1f}" y2="{label_y - 4.0:.1f}" stroke="{color}" stroke-width="2"{dash}/>')
            lines.append(
                f'<text x="{summary_x + 32.0:.1f}" y="{label_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">'
                f'{display_backend_label(backend)} p50={format_svg_number(median)}</text>'
            )
        axis_note = "单位接口耗时 k (us/次，对数横轴)" if use_log_x else "单位接口耗时 k (us/次)"
        lines.append(f'<text x="{margin_l + plot_w / 2:.1f}" y="{plot_bottom + 38.0:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{axis_note}</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def quantile_linear(values: Sequence[float], probability: float) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    position = max(0.0, min(1.0, probability)) * (len(ordered) - 1)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    ratio = position - lower
    return ordered[lower] * (1.0 - ratio) + ordered[upper] * ratio


def filter_iqr_outliers(series: Sequence[float]) -> List[float]:
    values = sorted(float(value) for value in series if float(value) > 0.0)
    if len(values) < 4:
        return values
    q1 = quantile_linear(values, 0.25)
    q3 = quantile_linear(values, 0.75)
    iqr = q3 - q1
    if iqr <= 0.0:
        return values
    low = q1 - 1.5 * iqr
    high = q3 + 1.5 * iqr
    filtered = [value for value in values if low <= value <= high]
    return filtered or values


def empirical_ecdf_svg_path(
    series: Sequence[float],
    *,
    min_x: float,
    max_x: float,
    margin_l: float,
    plot_top: float,
    plot_bottom: float,
    plot_w: float,
) -> str:
    values = sorted(max(float(value), 1e-12) for value in series if float(value) > 0.0)
    if not values:
        return ""
    domain_min = max(min_x, 0.0)
    if max_x > domain_min:
        domain_max = max_x
    else:
        domain_max = domain_min + max(domain_min * 0.10, 0.001)

    def x_for(value: float) -> float:
        return margin_l + ((value - domain_min) / (domain_max - domain_min)) * plot_w

    def y_for(probability: float) -> float:
        return plot_bottom - probability * (plot_bottom - plot_top)

    n = len(values)
    points: List[Tuple[float, float]] = [(x_for(values[0]), y_for(0.0))]
    previous_probability = 0.0
    for index, value in enumerate(values, start=1):
        x = x_for(value)
        next_probability = index / float(n)
        points.append((x, y_for(previous_probability)))
        points.append((x, y_for(next_probability)))
        previous_probability = next_probability
    points.append((x_for(values[-1]), y_for(1.0)))

    path = [f"M {points[0][0]:.1f} {points[0][1]:.1f}"]
    for x, y in points[1:]:
        path.append(f"L {x:.1f} {y:.1f}")
    return " ".join(path)


def empirical_ecdf_svg_path_with_mapper(
    series: Sequence[float],
    *,
    x_for: Any,
    plot_top: float,
    plot_bottom: float,
) -> str:
    values = sorted(max(float(value), 1e-12) for value in series if float(value) > 0.0)
    if not values:
        return ""

    def y_for(probability: float) -> float:
        return plot_bottom - probability * (plot_bottom - plot_top)

    n = len(values)
    points: List[Tuple[float, float]] = [(x_for(values[0]), y_for(0.0))]
    previous_probability = 0.0
    for index, value in enumerate(values, start=1):
        x = x_for(value)
        next_probability = index / float(n)
        points.append((x, y_for(previous_probability)))
        points.append((x, y_for(next_probability)))
        previous_probability = next_probability
    points.append((x_for(values[-1]), y_for(1.0)))
    path = [f"M {points[0][0]:.1f} {points[0][1]:.1f}"]
    for x, y in points[1:]:
        path.append(f"L {x:.1f} {y:.1f}")
    return " ".join(path)


def svg_api_k_distribution_density_figure(rows: Sequence[Tuple[Any, ...]]) -> str:
    api_order = [api for api in CHAPTER5_API_ORDER if any(str(row[1]) == api for row in rows)]
    if not rows or not api_order:
        return concept_canvas("接口单位代价密度分布", "缺少批量拟合 k distribution run。", [])
    grouped: Dict[Tuple[str, str], List[float]] = defaultdict(list)
    for backend, api, _repeat_id, k_us, _run_id, _warmup_mode in rows:
        grouped[(str(api), str(backend))].append(float(k_us))

    all_values = [
        value
        for values in grouped.values()
        for value in values
        if value > 0.0
    ]
    min_x = max(0.001, min(all_values) if all_values else 0.001)
    max_x = max(all_values) if all_values else 1.0
    if max_x <= min_x:
        max_x = min_x + max(min_x * 0.10, 0.001)
    log_min = math.log10(min_x)
    log_max = math.log10(max_x)
    if log_max <= log_min:
        log_max = log_min + 0.10

    width = 1260
    height = 620
    margin_l = 106.0
    margin_t = 124.0
    plot_w = 780.0
    plot_h = 350.0
    plot_top = margin_t
    plot_bottom = margin_t + plot_h
    legend_x = margin_l + plot_w + 58.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    append_svg_title_block(
        lines,
        width,
        "接口单位代价密度分布",
        subtitle="重复批量拟合样本的核密度估计；统一坐标系；曲线颜色区分测试项；横轴为对数坐标",
    )

    api_colors = {
        "open": "#2563eb",
        "read": "#dc2626",
        "write": "#059669",
        "lseek": "#7c3aed",
        "fstat": "#0891b2",
        "fsync": "#b45309",
        "close": "#ea580c",
        "fdatasync": "#4f46e5",
        "unlink": "#be185d",
    }
    fallback_colors = ("#2563eb", "#dc2626", "#059669", "#7c3aed", "#ea580c", "#0891b2")
    backend_specs = (
        ("native_posix", "N", "", 0.92, 0.10),
        ("shm_only", "T", ' stroke-dasharray="7 5"', 0.82, 0.06),
    )

    density_by_series: Dict[Tuple[str, str], List[Tuple[float, float]]] = {}
    max_density = 0.0
    for api in api_order:
        for backend, _mechanism_label, _dash, _stroke_opacity, _fill_opacity in backend_specs:
            series = sorted(grouped.get((api, backend), []))
            if not series:
                continue
            density_points = log10_kernel_density_points(
                series,
                log_min=log_min,
                log_max=log_max,
                point_count=128,
            )
            if not density_points:
                continue
            density_by_series[(api, backend)] = density_points
            max_density = max(max_density, max((density for _x_value, density in density_points), default=0.0))
    if max_density <= 0.0:
        return concept_canvas("接口单位代价密度分布", "缺少可绘制的正值 k 样本。", [])

    def x_for_log_value(log_value: float) -> float:
        return margin_l + ((log_value - log_min) / (log_max - log_min)) * plot_w

    def x_for(value: float) -> float:
        clamped = min(max(float(value), min_x), max_x)
        return x_for_log_value(math.log10(clamped))

    def y_for_density(density: float) -> float:
        return plot_bottom - (density / max_density) * plot_h

    grid_color = "#d6d6d6"
    axis_color = "#111111"
    for tick in range(5):
        ratio = tick / 4.0
        y = plot_bottom - ratio * plot_h
        density_value = ratio * max_density
        lines.append(f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="{grid_color}" stroke-width="1" stroke-opacity="0.70"/>')
        lines.append(f'<text x="{margin_l - 10.0:.1f}" y="{y + 4.0:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{format_svg_number(density_value)}</text>')

    x_tick_values = [min_x, 10 ** ((log_min + log_max) / 2.0), max_x]
    for tick_value in sorted(set(round(value, 12) for value in x_tick_values)):
        x = x_for(tick_value)
        lines.append(f'<line x1="{x:.1f}" y1="{plot_top:.1f}" x2="{x:.1f}" y2="{plot_bottom:.1f}" stroke="#eeeeee" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{plot_bottom + 28.0:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{format_svg_number(tick_value)}</text>')
    lines.append(f'<line x1="{margin_l:.1f}" y1="{plot_bottom:.1f}" x2="{margin_l + plot_w:.1f}" y2="{plot_bottom:.1f}" stroke="{axis_color}" stroke-width="1.2"/>')
    lines.append(f'<line x1="{margin_l:.1f}" y1="{plot_top:.1f}" x2="{margin_l:.1f}" y2="{plot_bottom:.1f}" stroke="{axis_color}" stroke-width="1.2"/>')
    lines.append(f'<text x="{margin_l + plot_w / 2:.1f}" y="{plot_bottom + 60.0:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">单位开销 k (us/次，对数坐标)</text>')
    lines.append(f'<text x="{margin_l - 72.0:.1f}" y="{plot_top + plot_h / 2:.1f}" transform="rotate(-90 {margin_l - 72.0:.1f} {plot_top + plot_h / 2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">概率密度</text>')

    for api_index, api in enumerate(api_order):
        color = api_colors.get(api, fallback_colors[api_index % len(fallback_colors)])
        for backend, mechanism_label, dash, stroke_opacity, fill_opacity in backend_specs:
            density_points = density_by_series.get((api, backend), [])
            series = sorted(grouped.get((api, backend), []))
            if not density_points or not series:
                continue
            top_points = [
                (
                    x_for_log_value(log_x_value),
                    y_for_density(density),
                )
                for log_x_value, density in density_points
            ]
            area_path = smooth_area_svg_path(top_points, plot_bottom)
            line_path = smooth_line_svg_path(top_points)
            series_key = f"{svg_escape(api)},{mechanism_label}"
            lines.append(f'<path data-series="{series_key}" d="{area_path}" fill="{color}" fill-opacity="{fill_opacity:.2f}" stroke="none"/>')
            lines.append(f'<path data-series="{series_key}" d="{line_path}" fill="none" stroke="{color}" stroke-width="2.4" stroke-opacity="{stroke_opacity:.2f}"{dash}/>')
            median = series[len(series) // 2]
            median_x = x_for(median)
            lines.append(f'<line data-series="{series_key}" x1="{median_x:.1f}" y1="{plot_bottom:.1f}" x2="{median_x:.1f}" y2="{plot_bottom - 26.0:.1f}" stroke="{color}" stroke-width="1.4" stroke-opacity="0.55" stroke-dasharray="3 4"/>')

    lines.append(f'<text x="{legend_x:.1f}" y="{plot_top + 4.0:.1f}" font-size="13" font-family="{BODY_FONT_FAMILY}" font-weight="600">机制</text>')
    for legend_index, (_backend, mechanism_label, dash, _stroke_opacity, _fill_opacity) in enumerate(backend_specs):
        legend_y = plot_top + 32.0 + legend_index * 30.0
        lines.append(f'<path d="M {legend_x:.1f} {legend_y:.1f} C {legend_x + 12.0:.1f} {legend_y - 13.0:.1f} {legend_x + 32.0:.1f} {legend_y - 13.0:.1f} {legend_x + 44.0:.1f} {legend_y:.1f}" fill="none" stroke="#111111" stroke-width="2.8"{dash}/>')
        lines.append(f'<text x="{legend_x + 56.0:.1f}" y="{legend_y + 4.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">k<tspan baseline-shift="sub" font-size="10">测试项,{mechanism_label}</tspan></text>')
    lines.append(f'<line x1="{legend_x:.1f}" y1="{plot_top + 88.0:.1f}" x2="{legend_x:.1f}" y2="{plot_top + 112.0:.1f}" stroke="#111111" stroke-width="1.6" stroke-opacity="0.60" stroke-dasharray="3 4"/>')
    lines.append(f'<text x="{legend_x + 16.0:.1f}" y="{plot_top + 104.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">p50 辅助线</text>')
    lines.append(f'<text x="{legend_x:.1f}" y="{plot_top + 142.0:.1f}" font-size="13" font-family="{BODY_FONT_FAMILY}" font-weight="600">测试项</text>')
    for api_index, api in enumerate(api_order):
        color = api_colors.get(api, fallback_colors[api_index % len(fallback_colors)])
        legend_y = plot_top + 170.0 + api_index * 28.0
        lines.append(f'<rect x="{legend_x:.1f}" y="{legend_y - 12.0:.1f}" width="22" height="10" fill="{color}" fill-opacity="0.72"/>')
        lines.append(f'<text x="{legend_x + 34.0:.1f}" y="{legend_y - 3.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">{svg_escape(api)}</text>')
    note_y = min(height - 28.0, plot_top + 170.0 + len(api_order) * 28.0 + 22.0)
    lines.append(f'<text x="{legend_x:.1f}" y="{note_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">同一坐标系比较曲线位置与宽度</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def kernel_density_points(
    series: Sequence[float],
    *,
    min_x: float,
    max_x: float,
    point_count: int = 96,
) -> List[Tuple[float, float]]:
    positive = [float(value) for value in series if float(value) > 0.0]
    if not positive:
        return []
    n = len(positive)
    if n > 1:
        mean = sum(positive) / n
        variance = sum((value - mean) ** 2 for value in positive) / (n - 1)
        sigma = math.sqrt(max(variance, 1e-12))
        bandwidth = 1.06 * sigma * (n ** -0.2)
    else:
        bandwidth = 0.0
    global_span = max(max_x - min_x, 1e-9)
    bandwidth = max(bandwidth, global_span / 80.0, 1e-6)
    sample_low = min(positive) - 4.0 * bandwidth
    sample_high = max(positive) + 4.0 * bandwidth
    draw_low = max(min_x, sample_low)
    draw_high = min(max_x, sample_high)
    if draw_high <= draw_low:
        center = min(max(positive[0], min_x), max_x)
        draw_low = max(min_x, center - 4.0 * bandwidth)
        draw_high = min(max_x, center + 4.0 * bandwidth)
    if draw_high <= draw_low:
        draw_low = min_x
        draw_high = max_x
    normalizer = n * bandwidth * math.sqrt(2.0 * math.pi)
    points: List[Tuple[float, float]] = []
    for index in range(max(2, point_count)):
        ratio = index / float(max(1, point_count - 1))
        x_value = draw_low + ratio * (draw_high - draw_low)
        density = sum(math.exp(-0.5 * ((x_value - sample) / bandwidth) ** 2) for sample in positive) / normalizer
        points.append((x_value, density))
    return points


def log10_kernel_density_points(
    series: Sequence[float],
    *,
    log_min: float,
    log_max: float,
    point_count: int = 96,
) -> List[Tuple[float, float]]:
    positive = [float(value) for value in series if float(value) > 0.0]
    if not positive:
        return []
    log_values = [math.log10(value) for value in positive]
    n = len(log_values)
    if n > 1:
        mean = sum(log_values) / n
        variance = sum((value - mean) ** 2 for value in log_values) / (n - 1)
        sigma = math.sqrt(max(variance, 1e-12))
        bandwidth = 1.06 * sigma * (n ** -0.2)
    else:
        bandwidth = 0.0
    global_span = max(log_max - log_min, 1e-9)
    bandwidth = max(bandwidth, global_span / 42.0, 0.025)
    sample_low = min(log_values) - 4.0 * bandwidth
    sample_high = max(log_values) + 4.0 * bandwidth
    draw_low = max(log_min, sample_low)
    draw_high = min(log_max, sample_high)
    if draw_high <= draw_low:
        center = min(max(log_values[0], log_min), log_max)
        draw_low = max(log_min, center - 4.0 * bandwidth)
        draw_high = min(log_max, center + 4.0 * bandwidth)
    if draw_high <= draw_low:
        draw_low = log_min
        draw_high = log_max
    normalizer = n * bandwidth * math.sqrt(2.0 * math.pi)
    points: List[Tuple[float, float]] = []
    for index in range(max(2, point_count)):
        ratio = index / float(max(1, point_count - 1))
        log_value = draw_low + ratio * (draw_high - draw_low)
        density = sum(math.exp(-0.5 * ((log_value - sample) / bandwidth) ** 2) for sample in log_values) / normalizer
        points.append((log_value, density))
    return points


def smooth_line_svg_path(points: Sequence[Tuple[float, float]]) -> str:
    if not points:
        return ""
    path = [f"M {points[0][0]:.1f} {points[0][1]:.1f}"]
    for start, end in zip(points, points[1:]):
        x0, y0 = start
        x1, y1 = end
        control_dx = (x1 - x0) / 3.0
        path.append(f"C {x0 + control_dx:.1f} {y0:.1f} {x1 - control_dx:.1f} {y1:.1f} {x1:.1f} {y1:.1f}")
    return " ".join(path)


def smooth_area_svg_path(points: Sequence[Tuple[float, float]], baseline_y: float) -> str:
    if not points:
        return ""
    line_path = smooth_line_svg_path(points)
    first_x = points[0][0]
    last_x = points[-1][0]
    return f"M {first_x:.1f} {baseline_y:.1f} L {points[0][0]:.1f} {points[0][1]:.1f} {line_path[2:]} L {last_x:.1f} {baseline_y:.1f} Z"


def fitted_lognormal_cdf_svg_path(
    series: Sequence[float],
    *,
    min_x: float,
    max_x: float,
    margin_l: float,
    plot_top: float,
    plot_bottom: float,
    plot_w: float,
    point_count: int = 48,
) -> str:
    positive = [max(float(value), 1e-12) for value in series if float(value) > 0.0]
    if not positive:
        return ""
    log_values = [math.log(value) for value in positive]
    mean = sum(log_values) / len(log_values)
    if len(log_values) > 1:
        variance = sum((value - mean) ** 2 for value in log_values) / (len(log_values) - 1)
        sigma = math.sqrt(max(variance, 1e-12))
    else:
        sigma = max(abs(mean) * 0.05, 1e-3)
    log_min = math.log10(min_x)
    log_max = math.log10(max_x)
    if log_max <= log_min:
        log_max = log_min + 1.0

    series_log_min = min(math.log10(value) for value in positive)
    series_log_max = max(math.log10(value) for value in positive)
    if series_log_max <= series_log_min:
        pad = 0.05
    else:
        pad = max(0.02, (series_log_max - series_log_min) * 0.35)
    draw_log_min = max(log_min, series_log_min - pad)
    draw_log_max = min(log_max, series_log_max + pad)
    if draw_log_max <= draw_log_min:
        center = (series_log_min + series_log_max) / 2.0
        draw_log_min = max(log_min, center - pad)
        draw_log_max = min(log_max, center + pad)

    def cdf_at_log10(x_log: float) -> float:
        x_value = 10 ** x_log
        z = (math.log(max(x_value, 1e-12)) - mean) / (sigma * math.sqrt(2.0))
        return min(1.0, max(0.0, 0.5 * (1.0 + math.erf(z))))

    def solve_log10_for_probability(target: float, low: float, high: float) -> float:
        left = low
        right = high
        for _ in range(48):
            mid = (left + right) / 2.0
            if cdf_at_log10(mid) < target:
                left = mid
            else:
                right = mid
        return (left + right) / 2.0

    probability_low = 0.01
    probability_stop = 0.998
    left_probability = cdf_at_log10(draw_log_min)
    right_probability = cdf_at_log10(draw_log_max)
    if left_probability < probability_low < right_probability:
        draw_log_min = solve_log10_for_probability(probability_low, draw_log_min, draw_log_max)
    if cdf_at_log10(draw_log_min) < probability_stop < right_probability:
        draw_log_max = solve_log10_for_probability(probability_stop, draw_log_min, draw_log_max)
    if draw_log_max <= draw_log_min:
        draw_log_min = max(log_min, series_log_min - pad)
        draw_log_max = min(log_max, series_log_max + pad)

    points: List[Tuple[float, float]] = []
    for index in range(max(2, point_count)):
        ratio = index / float(max(1, point_count - 1))
        x_log = draw_log_min + ratio * (draw_log_max - draw_log_min)
        probability = cdf_at_log10(x_log)
        x = margin_l + ((x_log - log_min) / (log_max - log_min)) * plot_w
        y = plot_bottom - probability * (plot_bottom - plot_top)
        points.append((x, y))

    path = [f"M {points[0][0]:.1f} {points[0][1]:.1f}"]
    for start, end in zip(points, points[1:]):
        x0, y0 = start
        x1, y1 = end
        control_dx = (x1 - x0) / 3.0
        path.append(f"C {x0 + control_dx:.1f} {y0:.1f} {x1 - control_dx:.1f} {y1:.1f} {x1:.1f} {y1:.1f}")
    return " ".join(path)


def svg_api_call_vector_figure(rows: Sequence[Tuple[Any, ...]]) -> str:
    if not rows:
        return concept_canvas("工作负载接口调用向量", "缺少可汇总的 results.csv 调用计数字段。", [])
    selected = [row for row in rows if str(row[1]) in ("native_posix", "shm_only", "tachyon")]
    workloads = sorted({str(row[0]) for row in selected})[:8]
    width = 1240
    height = 190 + len(workloads) * 76
    margin_l = 270
    margin_t = 120
    cell_w = 86
    cell_h = 32
    max_value = max((float(row[-1]) for row in selected), default=1.0)
    if max_value <= 0:
        max_value = 1.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    append_svg_title_block(lines, width, "工作负载接口调用向量", subtitle="单元格为逻辑接口调用次数，颜色深度表示相对规模")
    for col, api in enumerate(CHAPTER5_API_ORDER):
        x = margin_l + col * cell_w
        lines.append(f'<text x="{x + cell_w/2:.1f}" y="{margin_t - 22:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{svg_escape(api)}</text>')
    row_lookup = {(str(row[0]), str(row[1])): row for row in selected}
    y = margin_t
    for workload in workloads:
        display_workload = display_workload_label(workload)
        lines.append(f'<text x="{margin_l - 18:.1f}" y="{y + cell_h + 8:.1f}" text-anchor="end" font-size="14" font-family="{BODY_FONT_FAMILY}" font-weight="600">{svg_escape(display_workload)}</text>')
        for backend_idx, backend in enumerate(CHAPTER5_BACKEND_ORDER):
            row = row_lookup.get((workload, backend))
            if row is None:
                continue
            backend_y = y + backend_idx * (cell_h + 3)
            lines.append(f'<text x="{margin_l - 150:.1f}" y="{backend_y + cell_h/2 + 4:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">{display_backend_label(backend)}</text>')
            for col, value in enumerate(row[2:2 + len(CHAPTER5_API_ORDER)]):
                count = float(value)
                ratio = min(1.0, math.log10(count + 1.0) / math.log10(max_value + 1.0))
                shade = int(round(242 - ratio * 165))
                fill = f"#{shade:02x}{shade:02x}{shade:02x}"
                x = margin_l + col * cell_w
                lines.append(f'<rect x="{x:.1f}" y="{backend_y:.1f}" width="{cell_w - 6:.1f}" height="{cell_h:.1f}" fill="{fill}" stroke="#bbbbbb"/>')
                label = str(int(count)) if count < 100000 else f"{count/1000.0:.0f}k"
                text_fill = "#ffffff" if shade < 120 else "#111111"
                lines.append(f'<text x="{x + (cell_w - 6)/2:.1f}" y="{backend_y + cell_h/2 + 4:.1f}" text-anchor="middle" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="{text_fill}">{label}</text>')
        y += 3 * (cell_h + 3) + 24
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_residual_breakdown_figure(rows: Sequence[Tuple[Any, ...]]) -> str:
    if not rows:
        return concept_canvas("端到端耗时分解", "缺少可汇总的 completion / object request 字段。", [])
    representative_workloads = (
        "thesis:sequential",
        "thesis:random64k",
        "thesis:mixed",
        "thesis:w3_cfitsio_trace",
    )
    workload_rank = {workload: index for index, workload in enumerate(representative_workloads)}
    selected = [
        row for row in rows
        if str(row[1]) in ("shm_only", "tachyon") and str(row[0]) in workload_rank
    ]
    selected.sort(key=lambda row: (workload_rank[str(row[0])], 0 if str(row[1]) == "shm_only" else 1))
    width = 980
    height = 180 + len(selected) * 44
    margin_l = 260
    margin_t = 96
    plot_w = 560
    max_total = 0.0
    parsed_rows = []
    for row in selected:
        workload, backend = str(row[0]), str(row[1])
        write_s = optional_float(row[3]) or 0.0
        read_s = optional_float(row[4]) or 0.0
        barrier_s = optional_float(row[5]) or 0.0
        close_s = optional_float(row[6]) or 0.0
        if len(row) >= 16:
            foreground_completion_s = optional_float(row[8])
            object_completion_s = optional_float(row[9])
            object_after_foreground_s = optional_float(row[10])
            drain_completion_s = optional_float(row[11])
            drain_after_foreground_s = optional_float(row[12])
            if object_after_foreground_s is None:
                object_after_foreground_s = (
                    max(0.0, object_completion_s - foreground_completion_s)
                    if object_completion_s is not None and foreground_completion_s is not None
                    else 0.0
                )
            if drain_completion_s is not None and object_completion_s is not None:
                drain_tail_s = max(0.0, drain_completion_s - object_completion_s)
            elif drain_after_foreground_s is not None and object_after_foreground_s is not None:
                drain_tail_s = max(0.0, drain_after_foreground_s - object_after_foreground_s)
            else:
                drain_tail_s = 0.0
        else:
            object_after_foreground_s = optional_float(row[8]) or 0.0
            drain_tail_s = optional_float(row[9]) or 0.0
        values = [write_s + read_s, barrier_s + close_s, object_after_foreground_s or 0.0, drain_tail_s]
        max_total = max(max_total, sum(values))
        parsed_rows.append((workload, backend, values))
    if max_total <= 0.0:
        max_total = 1.0
    stage_labels = ("前台读写", "阶段等待", "对象尾部", "排空尾部")
    stage_ids = ("foreground", "stage_wait", "object_done", "drain")
    stage_fills = ("#111111", "url(#stage-wait-hatch)", "url(#object-done-vstripe)", "url(#drain-crosshatch)")
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<defs>',
        '<pattern id="stage-wait-hatch" patternUnits="userSpaceOnUse" width="8" height="8">',
        '<rect width="8" height="8" fill="#ffffff"/>',
        '<path d="M -2 8 L 8 -2 M 2 10 L 10 2" fill="none" stroke="#000000" stroke-width="2"/>',
        '</pattern>',
        '<pattern id="object-done-vstripe" patternUnits="userSpaceOnUse" width="8" height="8">',
        '<rect width="8" height="8" fill="#ffffff"/>',
        '<path d="M 2 0 L 2 8 M 6 0 L 6 8" fill="none" stroke="#000000" stroke-width="2"/>',
        '</pattern>',
        '<pattern id="drain-crosshatch" patternUnits="userSpaceOnUse" width="8" height="8">',
        '<rect width="8" height="8" fill="#ffffff"/>',
        '<path d="M 0 0 L 8 8 M 8 0 L 0 8" fill="none" stroke="#000000" stroke-width="2"/>',
        '</pattern>',
        '</defs>',
    ]
    append_svg_title_block(lines, width, "端到端耗时分解", subtitle="前台返回后，对象完成与后台排空仍需支付的尾部时间；单位为秒")
    legend_x = margin_l
    for idx, label in enumerate(stage_labels):
        x = legend_x + idx * 128
        lines.append(f'<rect data-stage="{stage_ids[idx]}" x="{x:.1f}" y="76" width="18" height="12" fill="{stage_fills[idx]}" stroke="#111111" stroke-width="2"/>')
        lines.append(f'<text x="{x + 26:.1f}" y="87" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(label)}</text>')
    for idx, (workload, backend, values) in enumerate(parsed_rows):
        y = margin_t + idx * 44
        case_label = f"{display_workload_label(workload)} {display_backend_label(backend)}"
        lines.append(f'<text x="{margin_l - 14:.1f}" y="{y + 16:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(case_label)}</text>')
        x = margin_l
        for stage_idx, value in enumerate(values):
            w = (value / max_total) * plot_w
            lines.append(f'<rect data-stage="{stage_ids[stage_idx]}" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="24" fill="{stage_fills[stage_idx]}" stroke="#111111" stroke-width="2"/>')
            if value > 0.0 and (w > 34 or stage_idx == 0):
                value_label = format_svg_number(value)
                if w > 34:
                    text_x = x + w - 5.0 if stage_idx == 0 else x + w / 2.0
                    text_anchor = "end" if stage_idx == 0 else "middle"
                    text_y = y - 4.0 if stage_idx == 0 else y + 16.0
                    needs_box = stage_idx != 0
                else:
                    text_x = x + max(w, 0.0) + 8.0
                    text_anchor = "start"
                    text_y = y + 16.0
                    needs_box = True
                if needs_box:
                    label_w = max(46.0, len(value_label) * 7.2 + 12.0)
                    label_x = text_x - label_w / 2.0 if text_anchor == "middle" else text_x - 6.0
                    lines.append(
                        f'<rect data-label-box="{stage_ids[stage_idx]}" x="{label_x:.1f}" '
                        f'y="{text_y - 13.0:.1f}" width="{label_w:.1f}" height="18.0" '
                        f'fill="#ffffff" stroke="#111111" stroke-width="2"/>'
                    )
                lines.append(f'<text data-label="{stage_ids[stage_idx]}" x="{text_x:.1f}" y="{text_y:.1f}" text-anchor="{text_anchor}" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="#111111">{value_label}</text>')
            x += w
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


F4_RT_RATE_ORDER = ("control_above_lambda", "near_threshold", "moderate", "heavy")
F4_RT_RATE_DISPLAY = {
    "control_above_lambda": "无拥塞",
    "near_threshold": "接近阈值",
    "moderate": "中等限速",
    "heavy": "重度限速",
}


def display_f4_rt_rate_label(label: str) -> str:
    return F4_RT_RATE_DISPLAY.get(label, label.replace("_", " "))


def sort_f4_rt_rate_labels(labels: Iterable[str]) -> List[str]:
    order = {label: index for index, label in enumerate(F4_RT_RATE_ORDER)}
    return sorted(set(labels), key=lambda label: (order.get(label, len(order)), label))


def summarize_float_series(values: Sequence[float]) -> Dict[str, float]:
    if not values:
        return {"count": 0.0, "mean": 0.0, "stddev": 0.0, "min": 0.0, "max": 0.0}
    return {
        "count": float(len(values)),
        "mean": fmean(values),
        "stddev": stdev(values) if len(values) > 1 else 0.0,
        "min": min(values),
        "max": max(values),
    }


def sample_run_dirs_for_rt_closure(rt_run_dir: pathlib.Path) -> List[pathlib.Path]:
    parent = rt_run_dir.parent
    prefix = f"{rt_run_dir.name}-s"
    if not parent.is_dir():
        return []
    return [
        path
        for path in sorted(parent.glob(f"{prefix}[0-9][0-9]"))
        if path.is_dir() and (path / "results.csv").is_file()
    ]


def build_f4_rt_gate_closure_rows(rt_run_dir: pathlib.Path) -> List[Tuple[Any, ...]]:
    residual_path = rt_run_dir / "rt_closure_episode_residuals.csv"
    if not residual_path.is_file():
        return []
    rows = read_csv_rows(residual_path)
    grouped: Dict[str, Dict[str, List[float]]] = {}
    for row in rows:
        rate_label = str(row.get("rate_label") or "").strip()
        if not rate_label:
            continue
        wait_ms = optional_float(row.get("wait_duration_ms"))
        predicted_ms = optional_float(row.get("predicted_gate_duration_ms"))
        residual_ms = optional_float(row.get("residual_ms"))
        evicted_pages = optional_float(row.get("evicted_pages_during_gate_episode"))
        if wait_ms is None or predicted_ms is None:
            continue
        bucket = grouped.setdefault(
            rate_label,
            {
                "wait_ms": [],
                "predicted_ms": [],
                "residual_ms": [],
                "evicted_pages": [],
            },
        )
        bucket["wait_ms"].append(wait_ms)
        bucket["predicted_ms"].append(predicted_ms)
        if residual_ms is not None:
            bucket["residual_ms"].append(residual_ms)
        if evicted_pages is not None:
            bucket["evicted_pages"].append(evicted_pages)

    result: List[Tuple[Any, ...]] = []
    for rate_label in sort_f4_rt_rate_labels(grouped):
        bucket = grouped[rate_label]
        wait_summary = summarize_float_series(bucket["wait_ms"])
        predicted_summary = summarize_float_series(bucket["predicted_ms"])
        residual_summary = summarize_float_series(bucket["residual_ms"])
        evicted_summary = summarize_float_series(bucket["evicted_pages"])
        result.append(
            (
                rate_label,
                int(wait_summary["count"]),
                format_num(wait_summary["mean"], 3),
                format_num(wait_summary["stddev"], 3),
                format_num(predicted_summary["mean"], 3),
                format_num(predicted_summary["stddev"], 3),
                format_num(residual_summary["mean"], 3),
                format_num(residual_summary["stddev"], 3),
                format_num(evicted_summary["mean"], 3),
            )
        )
    return result


def build_f4_rt_decoupling_rows(rt_run_dir: pathlib.Path) -> List[Tuple[Any, ...]]:
    residual_path = rt_run_dir / "rt_closure_episode_residuals.csv"
    if not residual_path.is_file():
        return []
    episode_rows = read_csv_rows(residual_path)
    mu_evict_by_rate: Dict[str, List[float]] = defaultdict(list)
    evicted_mib_by_sample: Dict[Tuple[str, str], float] = defaultdict(float)
    gate_seconds_by_sample: Dict[Tuple[str, str], float] = defaultdict(float)
    for row in episode_rows:
        rate_label = str(row.get("rate_label") or "").strip()
        if rate_label not in F4_RT_RATE_ORDER:
            continue
        value = optional_float(row.get("mu_evict_observed_mib_per_s"))
        if rate_label and value is not None:
            mu_evict_by_rate[rate_label].append(value)
        evicted_pages = optional_float(row.get("evicted_pages_during_gate_episode"))
        page_size_bytes = optional_float(row.get("page_size_bytes"))
        gate_ns = optional_float(row.get("gate_episode_duration_ns"))
        sample_id = str(row.get("sample_id") or "").strip()
        if (
            sample_id
            and evicted_pages is not None
            and page_size_bytes is not None
            and gate_ns is not None
            and gate_ns > 0.0
        ):
            evicted_mib_by_sample[(rate_label, sample_id)] += evicted_pages * page_size_bytes / float(1024 * 1024)
            gate_seconds_by_sample[(rate_label, sample_id)] += gate_ns / 1_000_000_000.0

    mu_wan_by_rate: Dict[str, List[float]] = defaultdict(list)
    lambda_by_rate: Dict[str, List[float]] = defaultdict(list)
    sample_dirs = sample_run_dirs_for_rt_closure(rt_run_dir)
    candidate_results_paths = [sample_dir / "results.csv" for sample_dir in sample_dirs]
    if not candidate_results_paths and (rt_run_dir / "results.csv").is_file():
        candidate_results_paths = [rt_run_dir / "results.csv"]
    for results_path in candidate_results_paths:
        for row in read_csv_rows(results_path):
            if row.get("status") not in ("ok", "SUCCESS", "PASS", None, ""):
                continue
            rate_label = str(row.get("rate_label") or "").strip()
            if rate_label not in F4_RT_RATE_ORDER:
                continue
            mu_wan = optional_float(row.get("mu_wan_observed_mib_per_s"))
            lambda_in = optional_float(row.get("lambda_in_mib_per_s"))
            if mu_wan is not None:
                mu_wan_by_rate[rate_label].append(mu_wan)
            if lambda_in is not None:
                lambda_by_rate[rate_label].append(lambda_in)

    result: List[Tuple[Any, ...]] = []
    for rate_label in sort_f4_rt_rate_labels(set(mu_evict_by_rate) | set(mu_wan_by_rate)):
        evict_summary = summarize_float_series(mu_evict_by_rate.get(rate_label, []))
        wan_summary = summarize_float_series(mu_wan_by_rate.get(rate_label, []))
        lambda_summary = summarize_float_series(lambda_by_rate.get(rate_label, []))
        evict_effective_samples = [
            evicted_mib / gate_seconds_by_sample[(sample_rate_label, sample_id)]
            for (sample_rate_label, sample_id), evicted_mib in evicted_mib_by_sample.items()
            if sample_rate_label == rate_label and gate_seconds_by_sample[(sample_rate_label, sample_id)] > 0.0
        ]
        evict_effective_summary = summarize_float_series(evict_effective_samples)
        result.append(
            (
                rate_label,
                int(evict_summary["count"]),
                int(wan_summary["count"]),
                format_num(wan_summary["mean"], 3),
                format_num(wan_summary["stddev"], 3),
                format_num(evict_summary["mean"], 3),
                format_num(evict_summary["stddev"], 3),
                int(evict_effective_summary["count"]),
                format_num(evict_effective_summary["mean"], 3),
                format_num(evict_effective_summary["stddev"], 3),
                format_num(lambda_summary["mean"], 3),
            )
        )
    return result


def svg_f4_rt_gate_closure_figure(rows: Sequence[Tuple[Any, ...]]) -> str:
    if not rows:
        return concept_canvas("可靠性等待预测与实测", "缺少 rt_closure_episode_residuals.csv。", [])
    width = 1120
    height = 640
    margin_l = 112.0
    margin_r = 64.0
    margin_t = 112.0
    margin_b = 122.0
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    max_y = max(max(float(row[2]), float(row[4])) for row in rows)
    max_y = max(1.0, math.ceil(max_y * 1.18 / 25.0) * 25.0)
    group_w = plot_w / max(1, len(rows))

    def y_for(value: float) -> float:
        return margin_t + plot_h - (value / max_y) * plot_h

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    lines.append(
        f'<text x="{width / 2:.1f}" y="{FIGURE_TITLE_Y_COMPACT}" text-anchor="middle" '
        f'font-size="{FIGURE_TITLE_FONT_SIZE}" font-family="{TITLE_FONT_FAMILY}">'
        f'可靠性等待时间 R<tspan baseline-shift="sub" font-size="18">T</tspan> 的预测与实测</text>'
    )
    lines.append(
        f'<text x="{width / 2:.1f}" y="{FIGURE_SUBTITLE_Y_COMPACT}" text-anchor="middle" '
        f'font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">'
        f'10 次重复实验；点为各限速档位的均值，误差条为单次等待波动</text>'
    )
    lines.append(f'<text x="36" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 36 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">单次等待时间 (ms)</text>')
    lines.append(f'<text x="{margin_l + plot_w/2:.1f}" y="{height - 30:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">限速档位</text>')
    for tick in range(6):
        value = max_y * tick / 5.0
        y = y_for(value)
        lines.append(f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="#dddddd" stroke-width="1"/>')
        lines.append(f'<text x="{margin_l - 10:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{value:.0f}</text>')
    lines.append(f'<line x1="{margin_l:.1f}" y1="{margin_t + plot_h:.1f}" x2="{margin_l + plot_w:.1f}" y2="{margin_t + plot_h:.1f}" stroke="#111111" stroke-width="1.2"/>')
    lines.append(f'<line x1="{margin_l:.1f}" y1="{margin_t:.1f}" x2="{margin_l:.1f}" y2="{margin_t + plot_h:.1f}" stroke="#111111" stroke-width="1.2"/>')

    observed_points: List[Tuple[float, float]] = []
    predicted_points: List[Tuple[float, float]] = []
    for index, row in enumerate(rows):
        rate_label = display_f4_rt_rate_label(str(row[0]))
        wait_mean = float(row[2])
        wait_std = float(row[3])
        predicted_mean = float(row[4])
        predicted_std = float(row[5])
        residual_mean = float(row[6])
        center_x = margin_l + group_w * (index + 0.5)
        observed_x = center_x - 20.0
        predicted_x = center_x + 20.0
        observed_y = y_for(wait_mean)
        predicted_y = y_for(predicted_mean)
        observed_points.append((observed_x, observed_y))
        predicted_points.append((predicted_x, predicted_y))
        for x, mean_value, std_value in (
            (observed_x, wait_mean, wait_std),
            (predicted_x, predicted_mean, predicted_std),
        ):
            y_low = y_for(max(0.0, mean_value - std_value))
            y_high = y_for(mean_value + std_value)
            lines.append(f'<line x1="{x:.1f}" y1="{y_high:.1f}" x2="{x:.1f}" y2="{y_low:.1f}" stroke="#555555" stroke-width="1"/>')
            lines.append(f'<line x1="{x - 5:.1f}" y1="{y_high:.1f}" x2="{x + 5:.1f}" y2="{y_high:.1f}" stroke="#555555" stroke-width="1"/>')
            lines.append(f'<line x1="{x - 5:.1f}" y1="{y_low:.1f}" x2="{x + 5:.1f}" y2="{y_low:.1f}" stroke="#555555" stroke-width="1"/>')
        lines.append(f'<circle cx="{observed_x:.1f}" cy="{observed_y:.1f}" r="5.5" fill="#111111" stroke="#111111"/>')
        lines.append(f'<rect x="{predicted_x - 5.0:.1f}" y="{predicted_y - 5.0:.1f}" width="10" height="10" fill="#ffffff" stroke="#111111" stroke-width="2"/>')
        lines.append(f'<line x1="{observed_x:.1f}" y1="{observed_y:.1f}" x2="{predicted_x:.1f}" y2="{predicted_y:.1f}" stroke="#777777" stroke-width="1" stroke-dasharray="4 4"/>')
        label_y = margin_t + plot_h + 28.0
        lines.append(f'<text x="{center_x:.1f}" y="{label_y:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(rate_label)}</text>')
        lines.append(f'<text x="{center_x:.1f}" y="{label_y + 21.0:.1f}" text-anchor="middle" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="#475569">差值={residual_mean:.3f} ms</text>')
    if len(observed_points) > 1:
        lines.append(f'<path d="{smooth_line_svg_path(observed_points)}" fill="none" stroke="#111111" stroke-width="2.2"/>')
        lines.append(f'<path d="{smooth_line_svg_path(predicted_points)}" fill="none" stroke="#111111" stroke-width="2.2" stroke-dasharray="7 5"/>')
    legend_y = margin_t + 16.0
    legend_x = margin_l + plot_w - 300.0
    lines.append(f'<circle cx="{legend_x:.1f}" cy="{legend_y:.1f}" r="5.5" fill="#111111" stroke="#111111"/>')
    lines.append(f'<text x="{legend_x + 18.0:.1f}" y="{legend_y + 4.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">实测等待</text>')
    lines.append(f'<rect x="{legend_x + 132.0:.1f}" y="{legend_y - 5.0:.1f}" width="10" height="10" fill="#ffffff" stroke="#111111" stroke-width="2"/>')
    lines.append(f'<text x="{legend_x + 150.0:.1f}" y="{legend_y + 4.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">理论预测</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_f4_rt_wan_evict_decoupling_figure(rows: Sequence[Tuple[Any, ...]]) -> str:
    if not rows:
        return concept_canvas("远端上传与本地释放速率对比", "缺少 R_T 10x 速率聚合数据。", [])
    width = 1120
    height = 640
    margin_l = 112.0
    margin_r = 64.0
    margin_t = 112.0
    margin_b = 122.0
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    max_y = max(max(float(row[3]), float(row[8])) for row in rows)
    max_y = max(1.0, math.ceil(max_y * 1.12 / 100.0) * 100.0)
    group_w = plot_w / max(1, len(rows))

    def y_for(value: float) -> float:
        return margin_t + plot_h - (value / max_y) * plot_h

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    append_svg_title_block(
        lines,
        width,
        "远端上传与本地释放速率对比",
        subtitle="同一 10 次重复实验；远端上传决定后台排空，本地释放决定前台恢复",
    )
    lines.append(f'<text x="36" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 36 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">速率 (MiB/s)</text>')
    lines.append(f'<text x="{margin_l + plot_w/2:.1f}" y="{height - 30:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">限速档位</text>')
    for tick in range(6):
        value = max_y * tick / 5.0
        y = y_for(value)
        lines.append(f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="#dddddd" stroke-width="1"/>')
        lines.append(f'<text x="{margin_l - 10:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{value:.0f}</text>')
    lines.append(f'<line x1="{margin_l:.1f}" y1="{margin_t + plot_h:.1f}" x2="{margin_l + plot_w:.1f}" y2="{margin_t + plot_h:.1f}" stroke="#111111" stroke-width="1.2"/>')
    lines.append(f'<line x1="{margin_l:.1f}" y1="{margin_t:.1f}" x2="{margin_l:.1f}" y2="{margin_t + plot_h:.1f}" stroke="#111111" stroke-width="1.2"/>')

    wan_points: List[Tuple[float, float]] = []
    evict_points: List[Tuple[float, float]] = []
    for index, row in enumerate(rows):
        rate_label = display_f4_rt_rate_label(str(row[0]))
        mu_wan = float(row[3])
        mu_wan_std = float(row[4])
        mu_evict = float(row[8])
        mu_evict_std = float(row[9])
        center_x = margin_l + group_w * (index + 0.5)
        wan_x = center_x - 20.0
        evict_x = center_x + 20.0
        wan_y = y_for(mu_wan)
        evict_y = y_for(mu_evict)
        wan_points.append((wan_x, wan_y))
        evict_points.append((evict_x, evict_y))
        for x, mean_value, std_value in (
            (wan_x, mu_wan, mu_wan_std),
            (evict_x, mu_evict, mu_evict_std),
        ):
            y_low = y_for(max(0.0, mean_value - std_value))
            y_high = y_for(mean_value + std_value)
            lines.append(f'<line x1="{x:.1f}" y1="{y_high:.1f}" x2="{x:.1f}" y2="{y_low:.1f}" stroke="#555555" stroke-width="1"/>')
            lines.append(f'<line x1="{x - 5:.1f}" y1="{y_high:.1f}" x2="{x + 5:.1f}" y2="{y_high:.1f}" stroke="#555555" stroke-width="1"/>')
            lines.append(f'<line x1="{x - 5:.1f}" y1="{y_low:.1f}" x2="{x + 5:.1f}" y2="{y_low:.1f}" stroke="#555555" stroke-width="1"/>')
        lines.append(f'<circle cx="{wan_x:.1f}" cy="{wan_y:.1f}" r="5.5" fill="#ffffff" stroke="#111111" stroke-width="2"/>')
        lines.append(f'<rect x="{evict_x - 5.0:.1f}" y="{evict_y - 5.0:.1f}" width="10" height="10" fill="#111111" stroke="#111111"/>')
        lines.append(f'<line x1="{wan_x:.1f}" y1="{wan_y:.1f}" x2="{evict_x:.1f}" y2="{evict_y:.1f}" stroke="#777777" stroke-width="1" stroke-dasharray="4 4"/>')
        label_y = margin_t + plot_h + 28.0
        lines.append(f'<text x="{center_x:.1f}" y="{label_y:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(rate_label)}</text>')
        ratio = mu_evict / mu_wan if mu_wan > 0.0 else 0.0
        lines.append(f'<text x="{center_x:.1f}" y="{label_y + 21.0:.1f}" text-anchor="middle" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="#475569">本地/远端={ratio:.1f}x</text>')
    if len(wan_points) > 1:
        lines.append(f'<path d="{smooth_line_svg_path(wan_points)}" fill="none" stroke="#111111" stroke-width="2.2" stroke-dasharray="7 5"/>')
        lines.append(f'<path d="{smooth_line_svg_path(evict_points)}" fill="none" stroke="#111111" stroke-width="2.2"/>')
    legend_y = margin_t + 16.0
    legend_x = margin_l + plot_w - 330.0
    lines.append(f'<circle cx="{legend_x:.1f}" cy="{legend_y:.1f}" r="5.5" fill="#ffffff" stroke="#111111" stroke-width="2"/>')
    lines.append(f'<text x="{legend_x + 18.0:.1f}" y="{legend_y + 4.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">远端上传速率</text>')
    lines.append(f'<rect x="{legend_x + 162.0:.1f}" y="{legend_y - 5.0:.1f}" width="10" height="10" fill="#111111" stroke="#111111"/>')
    lines.append(f'<text x="{legend_x + 180.0:.1f}" y="{legend_y + 4.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">本地释放速率</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def generate_f4_rt_closure_figures(output_dir: pathlib.Path,
                                   rt_run_dir: pathlib.Path = DEFAULT_F4_RT_CLOSURE_RUN_DIR,
                                   *,
                                   write_auxiliary_figures: bool = True) -> List[str]:
    if not rt_run_dir.is_dir():
        return []
    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    gate_rows = build_f4_rt_gate_closure_rows(rt_run_dir)
    decoupling_rows = build_f4_rt_decoupling_rows(rt_run_dir)
    if not gate_rows or not decoupling_rows:
        return []
    write_csv(
        data_dir / "F4_rt_gate_closure.csv",
        (
            "rate_label",
            "episode_count",
            "wait_mean_ms",
            "wait_stddev_ms",
            "predicted_gate_mean_ms",
            "predicted_gate_stddev_ms",
            "residual_mean_ms",
            "residual_stddev_ms",
            "evicted_pages_mean",
        ),
        gate_rows,
    )
    write_csv(
        data_dir / "F4_rt_wan_evict_decoupling.csv",
        (
            "rate_label",
            "mu_evict_episode_count",
            "mu_wan_sample_count",
            "mu_wan_mean_mib_per_s",
            "mu_wan_stddev_mib_per_s",
            "mu_evict_mean_mib_per_s",
            "mu_evict_stddev_mib_per_s",
            "mu_evict_effective_sample_count",
            "mu_evict_effective_mib_per_s",
            "mu_evict_effective_stddev_mib_per_s",
            "lambda_in_mean_mib_per_s",
        ),
        decoupling_rows,
    )
    written: List[str] = []
    if not write_auxiliary_figures:
        return written
    write_paper_figure(
        output_dir,
        "figures/f4_rt_gate_closure.svg",
        svg_f4_rt_gate_closure_figure(gate_rows),
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    write_paper_figure(
        output_dir,
        "figures/f4_rt_wan_evict_decoupling.svg",
        svg_f4_rt_wan_evict_decoupling_figure(decoupling_rows),
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def svg_f6_boundary_decoupling_figure(
    decoupling_rows: Sequence[Tuple[Any, ...]],
    x8_rows: Sequence[Mapping[str, str]],
) -> str:
    if not decoupling_rows or not x8_rows:
        return concept_canvas("收益边界与解耦", "缺少远端上传/本地释放或 X8 二维扫描数据。", [])

    width = 1280
    height = 700
    title_font = 30
    subtitle_font = 16
    section_font = 20
    label_font = 16
    value_font = 15
    axis_font = 16
    note_font = 16
    region_font = 16
    panel_y = 136.0
    panel_h = 350.0
    panel_gap = 82.0
    left_x = 92.0
    left_w = 480.0
    right_x = left_x + left_w + panel_gap
    right_w = 560.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<defs>',
        '<pattern id="f6-remote-hatch" patternUnits="userSpaceOnUse" width="8" height="8">',
        '<rect width="8" height="8" fill="#ffffff"/>',
        '<path d="M -2 8 L 8 -2 M 0 10 L 10 0" fill="none" stroke="#000000" stroke-width="2"/>',
        '</pattern>',
        '<pattern id="f6-input-dots" patternUnits="userSpaceOnUse" width="8" height="8">',
        '<rect width="8" height="8" fill="#ffffff"/>',
        '<circle cx="4" cy="4" r="1.6" fill="#000000"/>',
        '</pattern>',
        '<pattern id="f6-effective-fill" patternUnits="userSpaceOnUse" width="8" height="8">',
        '<rect width="8" height="8" fill="#ffffff"/>',
        '<path d="M 0 8 L 8 0" fill="none" stroke="#000000" stroke-width="2"/>',
        '</pattern>',
        '<pattern id="f6-mid-fill" patternUnits="userSpaceOnUse" width="8" height="8">',
        '<rect width="8" height="8" fill="#ffffff"/>',
        '<path d="M 4 0 L 4 8" fill="none" stroke="#000000" stroke-width="2"/>',
        '</pattern>',
        '<pattern id="f6-failed-fill" patternUnits="userSpaceOnUse" width="8" height="8">',
        '<rect width="8" height="8" fill="#ffffff"/>',
        '<circle cx="4" cy="4" r="1.6" fill="#000000"/>',
        '</pattern>',
        '</defs>',
    ]
    lines.append(
        f'<text x="{width / 2:.1f}" y="{FIGURE_TITLE_Y_COMPACT}" text-anchor="middle" '
        f'font-size="{title_font}" font-family="{TITLE_FONT_FAMILY}" font-weight="700">收益边界与解耦</text>'
    )
    lines.append(
        f'<text x="{width / 2:.1f}" y="{FIGURE_SUBTITLE_Y_COMPACT}" text-anchor="middle" '
        f'font-size="{subtitle_font}" font-family="{BODY_FONT_FAMILY}" fill="#111111" font-weight="500">'
        f'左侧验证远端对象上传不在本地释放关键路径；右侧标出工作集和同步频率的有效/失效区</text>'
    )
    lines.append(f'<text x="{left_x:.1f}" y="{panel_y - 24.0:.1f}" font-size="{section_font}" font-family="{BODY_FONT_FAMILY}" font-weight="700">A. 远端上传与本地释放</text>')
    lines.append(f'<text x="{right_x:.1f}" y="{panel_y - 24.0:.1f}" font-size="{section_font}" font-family="{BODY_FONT_FAMILY}" font-weight="700">B. 工作集 × 同步频率边界</text>')

    labels = [display_f4_rt_rate_label(str(row[0])) for row in decoupling_rows]
    mu_wan = [float(row[3]) for row in decoupling_rows]
    mu_release = [float(row[8]) for row in decoupling_rows]
    lambda_in = [float(row[10]) for row in decoupling_rows]
    max_rate = max([*mu_wan, *mu_release, *lambda_in, 1.0])
    bar_group_h = panel_h / max(1, len(labels))
    bar_h = min(22.0, bar_group_h / 4.0)
    axis_x = left_x + 120.0
    plot_w = left_w - 150.0
    lines.append(f'<line x1="{axis_x:.1f}" y1="{panel_y + panel_h:.1f}" x2="{axis_x + plot_w:.1f}" y2="{panel_y + panel_h:.1f}" stroke="#111111" stroke-width="1"/>')
    for idx, label in enumerate(labels):
        center_y = panel_y + idx * bar_group_h + bar_group_h / 2.0
        lines.append(f'<text x="{axis_x - 12.0:.1f}" y="{center_y + 5.0:.1f}" text-anchor="end" font-size="{label_font}" font-family="{BODY_FONT_FAMILY}" font-weight="500">{svg_escape(label)}</text>')
        for series_idx, (value, fill, name, series_id) in enumerate(
            (
                (mu_wan[idx], "url(#f6-remote-hatch)", "远端上传", "remote-upload"),
                (mu_release[idx], "#111111", "本地释放", "local-release"),
                (lambda_in[idx], "url(#f6-input-dots)", "前台写入", "foreground-input"),
            )
        ):
            y = center_y - bar_h * 1.8 + series_idx * (bar_h + 3.0)
            w = (value / max_rate) * plot_w
            lines.append(f'<rect x="{axis_x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{bar_h:.1f}" fill="{fill}" stroke="#111111" stroke-width="2"/>')
            value_label = format_svg_number(value)
            if fill == "#111111" and w > 54.0:
                text_x = axis_x + w - 6.0
                anchor = "end"
                text_fill = "#ffffff"
                print_fill_attr = ' data-print-fill="white"'
            else:
                text_x = axis_x + w + 7.0
                anchor = "start"
                text_fill = "#000000"
                print_fill_attr = ""
            lines.append(
                f'<text data-series="{series_id}"{print_fill_attr} x="{text_x:.1f}" y="{y + bar_h - 5.0:.1f}" '
                f'text-anchor="{anchor}" font-size="{value_font}" font-family="{BODY_FONT_FAMILY}" '
                f'fill="{text_fill}" font-weight="600">{value_label}</text>'
            )
    legend_y = panel_y + panel_h + 40.0
    for idx, (fill, name) in enumerate((("url(#f6-remote-hatch)", "远端上传"), ("#111111", "本地释放"), ("url(#f6-input-dots)", "前台写入"))):
        x = left_x + idx * 126.0
        lines.append(f'<rect x="{x:.1f}" y="{legend_y - 12.0:.1f}" width="20" height="12" fill="{fill}" stroke="#111111" stroke-width="2"/>')
        lines.append(f'<text x="{x + 28.0:.1f}" y="{legend_y - 1.0:.1f}" font-size="{label_font}" font-family="{BODY_FONT_FAMILY}" font-weight="500">{name}</text>')
    lines.append(f'<text x="{axis_x + plot_w / 2.0:.1f}" y="{legend_y + 34.0:.1f}" text-anchor="middle" font-size="{axis_font}" font-family="{BODY_FONT_FAMILY}" font-weight="600">速率 (MiB/s)</text>')

    grid_rows: Dict[Tuple[int, int], Dict[str, float]] = {}
    for row in x8_rows:
        ws = int(str(row.get("working_set_mib") or "0"))
        fsync = int(str(row.get("fsync_interval_ops") or "0"))
        grid_rows[(ws, fsync)] = {
            "throughput": float(row.get("throughput_mib_per_s") or 0.0),
            "sync_wait": float(row.get("sync_wait_seconds") or 0.0),
        }
    ws_values = sorted({key[0] for key in grid_rows})
    fsync_values = sorted({key[1] for key in grid_rows})
    regions = classify_x8_boundary_regions(grid_rows)
    cell_w = right_w / max(1, len(fsync_values))
    cell_h = panel_h / max(1, len(ws_values))
    max_throughput = max((value["throughput"] for value in grid_rows.values()), default=1.0)

    def cell_fill(throughput: float) -> str:
        ratio = 0.0 if max_throughput <= 0.0 else min(1.0, throughput / max_throughput)
        if ratio >= 0.70:
            return "url(#f6-effective-fill)"
        if ratio >= 0.25:
            return "url(#f6-mid-fill)"
        return "url(#f6-failed-fill)"

    lines.append(f'<rect x="{right_x:.1f}" y="{panel_y:.1f}" width="{right_w:.1f}" height="{panel_h:.1f}" fill="#fffefb" stroke="#d1d5db"/>')
    for row_idx, ws in enumerate(reversed(ws_values)):
        y = panel_y + row_idx * cell_h
        lines.append(f'<text x="{right_x - 12.0:.1f}" y="{y + cell_h / 2.0 + 5.0:.1f}" text-anchor="end" font-size="{label_font}" font-family="{BODY_FONT_FAMILY}" font-weight="500">{ws} MiB</text>')
        for col_idx, fsync in enumerate(fsync_values):
            x = right_x + col_idx * cell_w
            value = grid_rows[(ws, fsync)]
            lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w:.1f}" height="{cell_h:.1f}" fill="{cell_fill(value["throughput"])}" stroke="#eef2f7"/>')
            label_text = format_svg_number(value["throughput"])
            label_x = x + cell_w / 2.0
            label_y = y + cell_h / 2.0 - 2.0
            label_w = max(54.0, len(label_text) * 8.8 + 14.0)
            lines.append(
                f'<rect data-value-label-box="f6-boundary" x="{label_x - label_w / 2.0:.1f}" '
                f'y="{label_y - 18.0:.1f}" width="{label_w:.1f}" height="30.0" '
                f'fill="#ffffff" stroke="#111111" stroke-width="2"/>'
            )
            lines.append(f'<text x="{label_x:.1f}" y="{label_y + 3.0:.1f}" text-anchor="middle" font-size="{value_font}" font-family="{BODY_FONT_FAMILY}" fill="#111111" font-weight="600">{label_text}</text>')
            region = regions.get((ws, fsync), "")
            if region:
                stroke = "#111111" if region == "effective" else "#991b1b"
                dash = "" if region == "effective" else ' stroke-dasharray="6 4"'
                label = "有效区" if region == "effective" else "失效区"
                lines.append(f'<rect x="{x + 5.0:.1f}" y="{y + 5.0:.1f}" width="{cell_w - 10.0:.1f}" height="{cell_h - 10.0:.1f}" fill="none" stroke="{stroke}" stroke-width="2"{dash}/>')
                region_id = "effective" if region == "effective" else "failed"
                region_label_x = x + cell_w / 2.0
                region_label_y = y + cell_h - 15.0
                region_label_w = max(64.0, len(label) * 16.0 + 20.0)
                lines.append(
                    f'<rect data-region-label-box="{region_id}" x="{region_label_x - region_label_w / 2.0:.1f}" '
                    f'y="{region_label_y - 22.0:.1f}" width="{region_label_w:.1f}" height="32.0" '
                    f'fill="#ffffff" stroke="#111111" stroke-width="2"/>'
                )
                lines.append(
                    f'<text data-region-label="{region_id}" x="{region_label_x:.1f}" y="{region_label_y:.1f}" '
                    f'text-anchor="middle" font-size="{region_font}" font-family="{BODY_FONT_FAMILY}" '
                    f'fill="#111111" font-weight="700">{label}</text>'
                )
    for col_idx, fsync in enumerate(fsync_values):
        x = right_x + col_idx * cell_w + cell_w / 2.0
        lines.append(f'<text x="{x:.1f}" y="{panel_y + panel_h + 34.0:.1f}" text-anchor="middle" font-size="{axis_font}" font-family="{BODY_FONT_FAMILY}" font-weight="500">{fsync}</text>')
    lines.append(f'<text x="{right_x + right_w/2:.1f}" y="{panel_y + panel_h + 68.0:.1f}" text-anchor="middle" font-size="{axis_font}" font-family="{BODY_FONT_FAMILY}" font-weight="600">同步间隔 (每 N 次操作)</text>')
    lines.append(f'<text x="{right_x - 70.0:.1f}" y="{panel_y + panel_h/2:.1f}" transform="rotate(-90 {right_x - 70.0:.1f} {panel_y + panel_h/2:.1f})" text-anchor="middle" font-size="{axis_font}" font-family="{BODY_FONT_FAMILY}" font-weight="600">工作集大小</text>')
    lines.append(f'<text x="{right_x:.1f}" y="{height - 48.0:.1f}" font-size="{note_font}" font-family="{BODY_FONT_FAMILY}" fill="#111111" font-weight="500">有效区=高吞吐且低同步等待；失效区=低吞吐且高同步等待。</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def generate_f6_boundary_decoupling_figure(output_dir: pathlib.Path) -> List[str]:
    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    decoupling_path = data_dir / "F4_rt_wan_evict_decoupling.csv"
    x8_path = data_dir / "X8_workingset_sync_heatmap.csv"
    if not decoupling_path.is_file() or not x8_path.is_file():
        return []
    decoupling_rows: List[Tuple[Any, ...]] = []
    for row in read_csv_rows(decoupling_path):
        decoupling_rows.append(
            (
                row.get("rate_label", ""),
                row.get("mu_evict_episode_count", ""),
                row.get("mu_wan_sample_count", ""),
                row.get("mu_wan_mean_mib_per_s", "0"),
                row.get("mu_wan_stddev_mib_per_s", "0"),
                row.get("mu_evict_mean_mib_per_s", "0"),
                row.get("mu_evict_stddev_mib_per_s", "0"),
                row.get("mu_evict_effective_sample_count", ""),
                row.get("mu_evict_effective_mib_per_s", "0"),
                row.get("mu_evict_effective_stddev_mib_per_s", "0"),
                row.get("lambda_in_mean_mib_per_s", "0"),
            )
        )
    figure_path = figures_dir / "f6_boundary_decoupling.svg"
    write_text(figure_path, svg_f6_boundary_decoupling_figure(decoupling_rows, read_csv_rows(x8_path)))
    return [relpath(figure_path)]


def generate_chapter5_materials(output_dir: pathlib.Path,
                                thesis_dir: pathlib.Path,
                                realworld_dir: pathlib.Path,
                                w4_dir: pathlib.Path,
                                residual_thesis_dir: Optional[pathlib.Path] = None,
                                *,
                                write_auxiliary_figures: bool = True) -> List[str]:
    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    api_k_rows = build_chapter5_api_k_vector_rows()
    api_k_distribution_rows = build_chapter5_api_k_distribution_rows()
    call_vector_rows = build_chapter5_api_call_vector_rows(thesis_dir, realworld_dir, w4_dir)
    residual_rows = build_chapter5_residual_breakdown_rows(
        residual_thesis_dir or thesis_dir,
        realworld_dir,
        w4_dir,
    )

    write_csv(
        data_dir / "F4_api_k_vector.csv",
        ("backend", "api", "k_us", "run_id", "warmup_mode"),
        api_k_rows,
    )
    write_csv(
        data_dir / "F4_api_k_distribution.csv",
        ("backend", "api", "repeat_id", "k_us", "run_id", "warmup_mode"),
        api_k_distribution_rows,
    )
    write_csv(
        data_dir / "F4_api_call_vector.csv",
        ("workload", "backend", *CHAPTER5_API_ORDER, "total_ops"),
        call_vector_rows,
    )
    write_csv(
        data_dir / "F4_residual_breakdown.csv",
        (
            "workload",
            "backend",
            "elapsed_seconds",
            "write_seconds",
            "read_seconds",
            "barrier_seconds",
            "close_seconds",
            "sync_wait_seconds",
            "foreground_completion_seconds",
            "background_object_store_completion_seconds",
            "background_completion_after_foreground_seconds",
            "backend_drain_completion_seconds",
            "backend_drain_after_foreground_seconds",
            "object_putobject_calls",
            "object_upload_part_calls",
            "object_complete_multipart_calls",
        ),
        residual_rows,
    )

    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/f4_api_k_vector.svg",
        svg_api_k_vector_figure(api_k_rows),
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    if write_auxiliary_figures:
        write_paper_figure(
            output_dir,
            "figures/f4_api_k_ecdf.svg",
            svg_api_k_distribution_ecdf_figure(api_k_distribution_rows),
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )
        write_paper_figure(
            output_dir,
            "figures/f4_api_k_distribution_density.svg",
            svg_api_k_distribution_density_figure(api_k_distribution_rows),
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )
        write_paper_figure(
            output_dir,
            "figures/f4_api_call_vector.svg",
            svg_api_call_vector_figure(call_vector_rows),
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )
    write_paper_figure(
        output_dir,
        "figures/f4_residual_breakdown.svg",
        svg_residual_breakdown_figure(residual_rows),
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def aggregate_metric_groups(rows: Sequence[Dict[str, str]], group_keys: Sequence[str], metrics: Dict[str, str]) -> List[Dict[str, Any]]:
    grouped: Dict[Tuple[str, ...], Dict[str, List[float]]] = {}
    status_counts: Dict[Tuple[str, ...], Dict[str, int]] = {}
    for row in rows:
        if row.get("status") not in ("ok", "SUCCESS", "PASS", None, ""):
            continue
        key = tuple(row.get(k, "") for k in group_keys)
        bucket = grouped.setdefault(key, {metric_name: [] for metric_name in metrics})
        for metric_name, field_name in metrics.items():
            value = row.get(field_name, "")
            if value in ("", None):
                continue
            try:
                bucket[metric_name].append(float(value))
            except ValueError:
                continue
        contract_status = str(row.get("completion_contract_status") or "").strip()
        if contract_status:
            counts = status_counts.setdefault(key, defaultdict(int))
            counts[contract_status] += 1
    result: List[Dict[str, Any]] = []
    for key, metric_lists in sorted(grouped.items()):
        item: Dict[str, Any] = {group_keys[idx]: key[idx] for idx in range(len(group_keys))}
        item["metrics"] = {name: stats_summary(values) for name, values in metric_lists.items() if values}
        item["completion_contract_status_counts"] = dict(status_counts.get(key, {}))
        result.append(item)
    return result


def build_thesis_derived_rows(thesis_dir: pathlib.Path) -> List[Dict[str, str]]:
    rows = read_csv_rows(thesis_dir / "results.csv")
    derived: List[Dict[str, str]] = []
    for row in rows:
        item = dict(row)
        write_seconds = optional_float(row.get("write_seconds"))
        write_ops = optional_float(row.get("write_ops"))
        read_seconds = optional_float(row.get("read_seconds"))
        read_ops = optional_float(row.get("read_ops"))
        barrier_seconds = optional_float(row.get("barrier_seconds")) or 0.0
        close_seconds = optional_float(row.get("close_seconds")) or 0.0
        item["write_avg_latency_us"] = "" if not write_seconds or not write_ops else f"{(write_seconds / write_ops) * 1_000_000.0:.6f}"
        item["read_avg_latency_us"] = "" if not read_seconds or not read_ops else f"{(read_seconds / read_ops) * 1_000_000.0:.6f}"
        item["sync_wait_seconds"] = f"{(barrier_seconds + close_seconds):.6f}"
        derived.append(item)
    return derived


def build_realworld_derived_rows(realworld_dir: pathlib.Path) -> List[Dict[str, str]]:
    rows = read_csv_rows(realworld_dir / "results.csv")
    derived: List[Dict[str, str]] = []
    for row in rows:
        item = dict(row)
        item["write_p95_us"] = first_non_empty(row.get("write_p95_us"), row.get("write_p95_latency_us"))
        item["write_p99_us"] = first_non_empty(row.get("write_p99_us"), row.get("write_p99_latency_us"))
        item["read_p95_us"] = first_non_empty(row.get("read_p95_us"), row.get("read_p95_latency_us"))
        item["read_p99_us"] = first_non_empty(row.get("read_p99_us"), row.get("read_p99_latency_us"))
        derived.append(item)
    return derived


def build_thesis_derived_rows_from_dirs(run_dirs: Sequence[pathlib.Path]) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for run_dir in run_dirs:
        rows.extend(build_thesis_derived_rows(run_dir))
    return rows


def build_realworld_derived_rows_from_dirs(run_dirs: Sequence[pathlib.Path]) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for run_dir in run_dirs:
        rows.extend(build_realworld_derived_rows(run_dir))
    return rows


def build_w4_derived_rows(w4_dir: pathlib.Path) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for result_csv in sorted((w4_dir / "suite_runs/w4").glob("measured*/results.csv")):
        for row in read_csv_rows(result_csv):
            item = dict(row)
            write_stage_seconds = optional_float(row.get("write_stage_seconds"))
            data_write_ops = optional_float(row.get("data_write_ops"))
            verify_read_seconds = optional_float(row.get("verify_read_seconds"))
            verify_sample_count = optional_float(row.get("verify_sample_count"))
            flush_seconds = optional_float(row.get("flush_seconds")) or 0.0
            close_seconds = optional_float(row.get("close_seconds")) or 0.0
            item["write_avg_latency_us"] = "" if not write_stage_seconds or not data_write_ops else f"{(write_stage_seconds / data_write_ops) * 1_000_000.0:.6f}"
            item["read_avg_latency_us"] = "" if not verify_read_seconds or not verify_sample_count else f"{(verify_read_seconds / verify_sample_count) * 1_000_000.0:.6f}"
            item["sync_wait_seconds"] = f"{(flush_seconds + close_seconds):.6f}"
            if row.get("write_stage_throughput_mib_per_s"):
                item["throughput_mib_per_s"] = row["write_stage_throughput_mib_per_s"]
            elif row.get("application_write_throughput_mib_per_s"):
                item["throughput_mib_per_s"] = row["application_write_throughput_mib_per_s"]
            rows.append(item)
    return rows


def build_w4_single_run_derived_rows(w4_protocol_dir: pathlib.Path) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for result_csv in sorted((w4_protocol_dir / "suite_runs/w4").glob("measured*/results.csv")):
        for row in read_csv_rows(result_csv):
            item = dict(row)
            write_stage_seconds = optional_float(row.get("write_stage_seconds"))
            data_write_ops = optional_float(row.get("data_write_ops"))
            verify_read_seconds = optional_float(row.get("verify_read_seconds"))
            verify_sample_count = optional_float(row.get("verify_sample_count"))
            flush_seconds = optional_float(row.get("flush_seconds")) or 0.0
            close_seconds = optional_float(row.get("close_seconds")) or 0.0
            item["write_avg_latency_us"] = "" if not write_stage_seconds or not data_write_ops else f"{(write_stage_seconds / data_write_ops) * 1_000_000.0:.6f}"
            item["read_avg_latency_us"] = "" if not verify_read_seconds or not verify_sample_count else f"{(verify_read_seconds / verify_sample_count) * 1_000_000.0:.6f}"
            item["sync_wait_seconds"] = f"{(flush_seconds + close_seconds):.6f}"
            if row.get("write_stage_throughput_mib_per_s"):
                item["throughput_mib_per_s"] = row["write_stage_throughput_mib_per_s"]
            elif row.get("application_write_throughput_mib_per_s"):
                item["throughput_mib_per_s"] = row["application_write_throughput_mib_per_s"]
            rows.append(item)
    return rows


def build_w4_derived_rows_from_dirs(run_dirs: Sequence[pathlib.Path]) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for run_dir in run_dirs:
        rows.extend(build_w4_single_run_derived_rows(run_dir))
    return rows


def build_t3_long_rows(thesis_dir: pathlib.Path, realworld_dir: pathlib.Path, w4_dir: pathlib.Path) -> List[Tuple[str, ...]]:
    rows: List[Tuple[str, ...]] = []
    for group in collect_t3_group_entries(thesis_dir, realworld_dir, w4_dir):
        m = group["metrics"]
        rows.append(
            (
                f"{group['suite']}:{group['workload']}",
                group["backend"],
                format_num(m.get("elapsed_seconds", {}).get("mean")),
                format_num(m.get("throughput_mib_per_s", {}).get("mean")),
                format_num(m.get("write_avg_latency_us", {}).get("mean")),
                format_num(m.get("read_avg_latency_us", {}).get("mean")),
                format_num(m.get("write_p95_us", {}).get("mean")),
                format_num(m.get("write_p99_us", {}).get("mean")),
                format_num(m.get("read_p95_us", {}).get("mean")),
                format_num(m.get("read_p99_us", {}).get("mean")),
                format_num(m.get("sync_wait_seconds", {}).get("mean"), 6),
                format_num(m.get("foreground_completion_seconds", {}).get("mean"), 6),
                format_num(m.get("background_object_store_completion_seconds", {}).get("mean"), 6),
                format_num(m.get("background_completion_after_foreground_seconds", {}).get("mean"), 6),
                format_num(m.get("backend_drain_completion_seconds", {}).get("mean"), 6),
                format_num(m.get("backend_drain_after_foreground_seconds", {}).get("mean"), 6),
                str(int(group.get("completion_contract_status_counts", {}).get("ok", 0))),
                str(int(group.get("completion_contract_status_counts", {}).get("checkpoint_only", 0))),
                str(int(group.get("completion_contract_status_counts", {}).get("insufficient_evidence", 0))),
            )
        )
    return rows


def collect_t3_group_entries(thesis_dir: pathlib.Path,
                             realworld_dir: pathlib.Path,
                             w4_dir: pathlib.Path) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    suite_specs = [
        (
            "thesis",
            thesis_dir.name,
            aggregate_metric_groups(
                build_thesis_derived_rows(thesis_dir),
                ("workload", "backend"),
                {
                    "elapsed_seconds": "elapsed_seconds",
                    "throughput_mib_per_s": "throughput_mib_per_s",
                    "write_avg_latency_us": "write_avg_latency_us",
                    "read_avg_latency_us": "read_avg_latency_us",
                    "write_p95_us": "write_p95_us",
                    "write_p99_us": "write_p99_us",
                    "read_p95_us": "read_p95_us",
                    "read_p99_us": "read_p99_us",
                    "sync_wait_seconds": "sync_wait_seconds",
                    **SPLIT_COMPLETION_METRICS,
                },
            ),
        ),
        (
            "realworld",
            realworld_dir.name,
            aggregate_metric_groups(
                build_realworld_derived_rows(realworld_dir),
                ("workload", "backend"),
                {
                    "elapsed_seconds": "elapsed_seconds",
                    "throughput_mib_per_s": "throughput_mib_per_s",
                    "write_avg_latency_us": "write_avg_latency_us",
                    "read_avg_latency_us": "read_avg_latency_us",
                    "write_p95_us": "write_p95_latency_us",
                    "write_p99_us": "write_p99_latency_us",
                    "read_p95_us": "read_p95_latency_us",
                    "read_p99_us": "read_p99_latency_us",
                    "sync_wait_seconds": "sync_wait_seconds",
                    **SPLIT_COMPLETION_METRICS,
                },
            ),
        ),
        (
            "w4",
            w4_dir.name,
            aggregate_metric_groups(
                build_w4_derived_rows(w4_dir),
                ("workload", "backend"),
                {
                    "elapsed_seconds": "elapsed_seconds",
                    "throughput_mib_per_s": "throughput_mib_per_s",
                    "write_avg_latency_us": "write_avg_latency_us",
                    "read_avg_latency_us": "read_avg_latency_us",
                    "write_p95_us": "write_p95_us",
                    "write_p99_us": "write_p99_us",
                    "read_p95_us": "read_p95_us",
                    "read_p99_us": "read_p99_us",
                    "sync_wait_seconds": "sync_wait_seconds",
                    **SPLIT_COMPLETION_METRICS,
                },
            ),
        ),
    ]
    for suite_name, source_run, groups in suite_specs:
        for group in groups:
            item = dict(group)
            item["suite"] = suite_name
            item["source_run"] = source_run
            entries.append(item)
    return entries


def max_metric_mean(metrics: Dict[str, Dict[str, float]], names: Sequence[str]) -> Optional[float]:
    values = [
        metric.get("mean")
        for name, metric in metrics.items()
        if name in names and isinstance(metric, dict) and metric.get("mean") is not None
    ]
    if not values:
        return None
    return max(float(value) for value in values)


def pct_delta(baseline_value: Optional[float], variant_value: Optional[float]) -> Optional[float]:
    if baseline_value in (None, 0.0) or variant_value is None:
        return None
    return ((float(variant_value) - float(baseline_value)) / float(baseline_value)) * 100.0


def t5_run_dirs_complete(run_dirs: Dict[str, pathlib.Path]) -> bool:
    required_files = ("results.csv", "aggregate_summary.json", "manifest.json", "decision.out")
    for run_dir in run_dirs.values():
        if not run_dir.is_dir():
            return False
        for filename in required_files:
            if not (run_dir / filename).is_file():
                return False
        manifest = safe_load_json(run_dir / "manifest.json")
        if str(manifest.get("mode") or "").strip().upper() != "EXECUTION":
            return False
        exit_code_value = manifest.get("exit_code")
        if exit_code_value in (None, ""):
            return False
        if int(exit_code_value) != 0:
            return False
    return True


def collect_completed_t5_run_groups() -> List[Tuple[str, Dict[str, pathlib.Path]]]:
    groups = (
        ("t5_thesis", DEFAULT_T5_THESIS_RUNS),
        ("t5_realworld", DEFAULT_T5_REALWORLD_RUNS),
        ("t5_thesis_extended", DEFAULT_T5_THESIS_EXTENDED_RUNS),
        ("t5_cfitsio", DEFAULT_T5_CFITSIO_RUNS),
    )
    completed: List[Tuple[str, Dict[str, pathlib.Path]]] = []
    for group_name, run_dirs in groups:
        if t5_run_dirs_complete(run_dirs):
            completed.append((group_name, run_dirs))
    return completed


def build_t5_metadata(t5_rows: Sequence[Tuple[str, ...]]) -> Dict[str, Any]:
    completed_groups = collect_completed_t5_run_groups()
    workloads = sorted(
        {
            str(row[3]).strip()
            for row in t5_rows
            if len(row) > 3 and str(row[3]).strip()
        }
    )
    group_paths = {
        group_name: {lane: relpath(path) for lane, path in run_dirs.items()}
        for group_name, run_dirs in completed_groups
    }
    return {
        "completed": bool(t5_rows),
        "row_count": len(t5_rows),
        "workloads": workloads,
        "group_paths": group_paths,
    }


def w4_parameter_matrix_source_paths() -> Dict[str, Sequence[pathlib.Path]]:
    return {
        "w4_parameter_matrix_create": (
            DEFAULT_W4_MATRIX_CREATE_DIR,
            DEFAULT_W4_MATRIX_CREATE_TACHYON_REFRESH_DIR,
        ),
        "w4_parameter_matrix_update": (
            DEFAULT_W4_MATRIX_UPDATE_DIR,
            DEFAULT_W4_MATRIX_UPDATE_TACHYON_REFRESH_DIR,
        ),
    }


def summarize_t5_run_rows(rows: Sequence[Dict[str, str]]) -> Dict[str, Dict[str, Any]]:
    groups = aggregate_metric_groups(
        rows,
        ("workload",),
        {
            "elapsed_seconds": "elapsed_seconds",
            "throughput_mib_per_s": "throughput_mib_per_s",
            "write_avg_latency_us": "write_avg_latency_us",
            "read_avg_latency_us": "read_avg_latency_us",
            "write_p95_us": "write_p95_us",
            "write_p99_us": "write_p99_us",
            "read_p95_us": "read_p95_us",
            "read_p99_us": "read_p99_us",
            "sync_wait_seconds": "sync_wait_seconds",
        },
    )
    summaries: Dict[str, Dict[str, Any]] = {}
    for group in groups:
        metrics = group["metrics"]
        summaries[group["workload"]] = {
            "elapsed_seconds": metrics.get("elapsed_seconds", {}).get("mean"),
            "throughput_mib_per_s": metrics.get("throughput_mib_per_s", {}).get("mean"),
            "avg_latency_us": max_metric_mean(metrics, ("write_avg_latency_us", "read_avg_latency_us")),
            "p95_us": max_metric_mean(metrics, ("write_p95_us", "read_p95_us")),
            "p99_us": max_metric_mean(metrics, ("write_p99_us", "read_p99_us")),
            "sync_wait_seconds": metrics.get("sync_wait_seconds", {}).get("mean"),
        }
    return summaries


def build_t5_suite_summary(run_dirs: Dict[str, pathlib.Path],
                           row_loader: Any) -> Dict[str, Dict[str, Dict[str, Any]]]:
    summary: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for lane, run_dir in run_dirs.items():
        rows = [row for row in row_loader(run_dir) if row.get("backend") == "tachyon"]
        workload_summary = summarize_t5_run_rows(rows)
        for workload, metrics in workload_summary.items():
            lane_bucket = summary.setdefault(workload, {})
            lane_bucket[lane] = {
                "metrics": metrics,
                "run_dir": run_dir,
            }
    return summary


def build_cfitsio_t5_rows(run_dir: pathlib.Path) -> List[Dict[str, str]]:
    rows = [row for row in safe_read_csv_rows(run_dir / "results.csv") if str(row.get("backend") or "") == "tachyon"]
    derived: List[Dict[str, str]] = []
    for row in rows:
        item = dict(row)
        sync_wait = (optional_float(row.get("flush_seconds")) or 0.0) + (optional_float(row.get("close_seconds")) or 0.0)
        throughput = optional_float(
            row.get("throughput_mib_per_s")
            or row.get("write_stage_throughput_mib_per_s")
            or row.get("application_write_throughput_mib_per_s")
        )
        item["throughput_mib_per_s"] = "" if throughput is None else format_num(throughput, 6)
        item["write_avg_latency_us"] = first_non_empty(row.get("write_p50_us"), row.get("write_p95_us"))
        item["read_avg_latency_us"] = first_non_empty(row.get("read_p50_us"), row.get("read_p95_us"))
        item["sync_wait_seconds"] = format_num(sync_wait, 6)
        derived.append(item)
    return derived


def build_t5_rows() -> List[Tuple[str, ...]]:
    if not t5_run_dirs_complete(DEFAULT_T5_THESIS_RUNS) or not t5_run_dirs_complete(DEFAULT_T5_REALWORLD_RUNS):
        return []

    suite_summaries: List[Tuple[str, Dict[str, Dict[str, Dict[str, Any]]]]] = [
        ("thesis", build_t5_suite_summary(DEFAULT_T5_THESIS_RUNS, build_thesis_derived_rows)),
        ("realworld", build_t5_suite_summary(DEFAULT_T5_REALWORLD_RUNS, build_realworld_derived_rows)),
    ]
    if t5_run_dirs_complete(DEFAULT_T5_THESIS_EXTENDED_RUNS):
        suite_summaries.append(("thesis", build_t5_suite_summary(DEFAULT_T5_THESIS_EXTENDED_RUNS, build_thesis_derived_rows)))
    if t5_run_dirs_complete(DEFAULT_T5_CFITSIO_RUNS):
        suite_summaries.append(("cfitsio", build_t5_suite_summary(DEFAULT_T5_CFITSIO_RUNS, build_cfitsio_t5_rows)))
    rows: List[Tuple[str, ...]] = []
    for suite_name, suite_summary in suite_summaries:
        for workload, lane_entries in sorted(suite_summary.items()):
            baseline_entry = lane_entries.get("baseline")
            if baseline_entry is None:
                continue
            baseline_metrics = baseline_entry["metrics"]
            for lane in tuple(T5_LANE_METADATA.keys()):
                variant_entry = lane_entries.get(lane)
                if variant_entry is None:
                    continue
                variant_metrics = variant_entry["metrics"]
                meta = T5_LANE_METADATA[lane]
                rows.append(
                    (
                        meta["ablation_item"],
                        lane,
                        "baseline",
                        f"{suite_name}:{workload}",
                        format_pct(pct_delta(baseline_metrics.get("elapsed_seconds"), variant_metrics.get("elapsed_seconds"))),
                        format_pct(pct_delta(baseline_metrics.get("throughput_mib_per_s"), variant_metrics.get("throughput_mib_per_s"))),
                        format_pct(pct_delta(baseline_metrics.get("avg_latency_us"), variant_metrics.get("avg_latency_us"))),
                        format_pct(pct_delta(baseline_metrics.get("p95_us"), variant_metrics.get("p95_us"))),
                        format_pct(pct_delta(baseline_metrics.get("p99_us"), variant_metrics.get("p99_us"))),
                        format_pct(pct_delta(baseline_metrics.get("sync_wait_seconds"), variant_metrics.get("sync_wait_seconds"))),
                        meta["benefit_breakdown"],
                        meta["lane_definition"],
                        meta["validity_note"],
                        f"baseline={relpath(baseline_entry['run_dir'])}; variant={relpath(variant_entry['run_dir'])}",
                    )
                )
    return rows


def build_t3_wide_rows(thesis_dir: pathlib.Path,
                       realworld_dir: pathlib.Path,
                       w4_dir: pathlib.Path) -> List[Tuple[str, ...]]:
    grouped_rows: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for entry in collect_t3_group_entries(thesis_dir, realworld_dir, w4_dir):
        key = (entry["suite"], entry["workload"])
        row = grouped_rows.setdefault(
            key,
            {
                "suite": entry["suite"],
                "workload": entry["workload"],
                "source_run": entry["source_run"],
            },
        )
        alias = BACKEND_ALIAS.get(entry["backend"], entry["backend"])
        metrics = entry["metrics"]
        row[f"{alias}_total_time_s"] = format_num(metrics.get("elapsed_seconds", {}).get("mean"), 6)
        row[f"{alias}_throughput_mib_s"] = format_num(metrics.get("throughput_mib_per_s", {}).get("mean"), 6)
        row[f"{alias}_avg_latency_us"] = format_num(
            max_metric_mean(metrics, ("write_avg_latency_us", "read_avg_latency_us")),
            6,
        )
        row[f"{alias}_p95_us"] = format_num(
            max_metric_mean(metrics, ("write_p95_us", "read_p95_us")),
            6,
        )
        row[f"{alias}_p99_us"] = format_num(
            max_metric_mean(metrics, ("write_p99_us", "read_p99_us")),
            6,
        )
        row[f"{alias}_sync_wait_s"] = format_num(metrics.get("sync_wait_seconds", {}).get("mean"), 6)
        row[f"{alias}_write_avg_latency_us"] = format_num(metrics.get("write_avg_latency_us", {}).get("mean"), 6)
        row[f"{alias}_read_avg_latency_us"] = format_num(metrics.get("read_avg_latency_us", {}).get("mean"), 6)
        row[f"{alias}_write_p95_us"] = format_num(metrics.get("write_p95_us", {}).get("mean"), 6)
        row[f"{alias}_read_p95_us"] = format_num(metrics.get("read_p95_us", {}).get("mean"), 6)
        row[f"{alias}_write_p99_us"] = format_num(metrics.get("write_p99_us", {}).get("mean"), 6)
        row[f"{alias}_read_p99_us"] = format_num(metrics.get("read_p99_us", {}).get("mean"), 6)
    rows: List[Tuple[str, ...]] = []
    for key in sorted(grouped_rows):
        row = grouped_rows[key]
        rows.append(
            (
                row["suite"],
                row["workload"],
                row.get("posix_total_time_s", ""),
                row.get("posix_throughput_mib_s", ""),
                row.get("posix_avg_latency_us", ""),
                row.get("posix_p95_us", ""),
                row.get("posix_p99_us", ""),
                row.get("posix_sync_wait_s", ""),
                row.get("posix_write_avg_latency_us", ""),
                row.get("posix_read_avg_latency_us", ""),
                row.get("posix_write_p95_us", ""),
                row.get("posix_read_p95_us", ""),
                row.get("posix_write_p99_us", ""),
                row.get("posix_read_p99_us", ""),
                row.get("ramfs_total_time_s", ""),
                row.get("ramfs_throughput_mib_s", ""),
                row.get("ramfs_avg_latency_us", ""),
                row.get("ramfs_p95_us", ""),
                row.get("ramfs_p99_us", ""),
                row.get("ramfs_sync_wait_s", ""),
                row.get("ramfs_write_avg_latency_us", ""),
                row.get("ramfs_read_avg_latency_us", ""),
                row.get("ramfs_write_p95_us", ""),
                row.get("ramfs_read_p95_us", ""),
                row.get("ramfs_write_p99_us", ""),
                row.get("ramfs_read_p99_us", ""),
                row.get("gateway_total_time_s", ""),
                row.get("gateway_throughput_mib_s", ""),
                row.get("gateway_avg_latency_us", ""),
                row.get("gateway_p95_us", ""),
                row.get("gateway_p99_us", ""),
                row.get("gateway_sync_wait_s", ""),
                row.get("gateway_write_avg_latency_us", ""),
                row.get("gateway_read_avg_latency_us", ""),
                row.get("gateway_write_p95_us", ""),
                row.get("gateway_read_p95_us", ""),
                row.get("gateway_write_p99_us", ""),
                row.get("gateway_read_p99_us", ""),
                row["source_run"],
            )
        )
    return rows


def build_d2_rows(thesis_dir: pathlib.Path, realworld_dir: pathlib.Path, w4_dir: pathlib.Path) -> List[Tuple[str, ...]]:
    rows: List[Tuple[str, ...]] = []
    thesis_dirs = list(DEFAULT_D2_THESIS_BASE_DIRS) + discover_benchmark_run_dirs(BENCH_RUNS_ROOT, DEFAULT_D2_THESIS_EXTRA_PREFIXES)
    realworld_dirs = list(DEFAULT_D2_REALWORLD_BASE_DIRS) + discover_benchmark_run_dirs(BENCH_RUNS_ROOT, DEFAULT_D2_REALWORLD_EXTRA_PREFIXES)
    w4_protocol_dirs = list(DEFAULT_D2_W4_BASE_DIRS) + discover_benchmark_run_dirs(V2_PROTOCOL_RUNS_ROOT, DEFAULT_D2_W4_PROTOCOL_EXTRA_PREFIXES, "decision.out")
    suites = [
        ("thesis", aggregate_metric_groups(build_thesis_derived_rows_from_dirs(thesis_dirs or [thesis_dir]), ("workload", "backend"), {
            "elapsed_seconds": "elapsed_seconds",
            "throughput_mib_per_s": "throughput_mib_per_s",
            "write_avg_latency_us": "write_avg_latency_us",
            "read_avg_latency_us": "read_avg_latency_us",
            "write_p95_us": "write_p95_us",
            "write_p99_us": "write_p99_us",
            "sync_wait_seconds": "sync_wait_seconds",
        })),
        ("realworld", aggregate_metric_groups(build_realworld_derived_rows_from_dirs(realworld_dirs or [realworld_dir]), ("workload", "backend"), {
            "elapsed_seconds": "elapsed_seconds",
            "throughput_mib_per_s": "throughput_mib_per_s",
            "write_avg_latency_us": "write_avg_latency_us",
            "read_avg_latency_us": "read_avg_latency_us",
            "write_p95_us": "write_p95_latency_us",
            "write_p99_us": "write_p99_latency_us",
            "sync_wait_seconds": "sync_wait_seconds",
        })),
        ("w4", aggregate_metric_groups(build_w4_derived_rows_from_dirs(w4_protocol_dirs or [w4_dir]), ("workload", "backend"), {
            "elapsed_seconds": "elapsed_seconds",
            "throughput_mib_per_s": "throughput_mib_per_s",
            "write_avg_latency_us": "write_avg_latency_us",
            "read_avg_latency_us": "read_avg_latency_us",
            "write_p95_us": "write_p95_us",
            "write_p99_us": "write_p99_us",
            "sync_wait_seconds": "sync_wait_seconds",
        })),
    ]
    for suite_name, groups in suites:
        for group in groups:
            for metric_name, summary in group["metrics"].items():
                rows.append(
                    (
                        suite_name,
                        group["workload"],
                        group["backend"],
                        metric_name,
                        int(summary["count"]),
                        format_num(summary["mean"], 6),
                        format_num(summary["stddev"], 6),
                        format_num(summary["ci95_half_width"], 6),
                        format_num(summary["ci95_lower"], 6),
                        format_num(summary["ci95_upper"], 6),
                    )
                )
    return rows


def collect_d2_raw_metric_samples(
    thesis_dir: pathlib.Path,
    realworld_dir: pathlib.Path,
    w4_dir: pathlib.Path,
) -> Dict[Tuple[str, str, str, str], List[float]]:
    thesis_dirs = list(DEFAULT_D2_THESIS_BASE_DIRS) + discover_benchmark_run_dirs(BENCH_RUNS_ROOT, DEFAULT_D2_THESIS_EXTRA_PREFIXES)
    realworld_dirs = list(DEFAULT_D2_REALWORLD_BASE_DIRS) + discover_benchmark_run_dirs(BENCH_RUNS_ROOT, DEFAULT_D2_REALWORLD_EXTRA_PREFIXES)
    w4_protocol_dirs = list(DEFAULT_D2_W4_BASE_DIRS) + discover_benchmark_run_dirs(V2_PROTOCOL_RUNS_ROOT, DEFAULT_D2_W4_PROTOCOL_EXTRA_PREFIXES, "decision.out")
    metric_sources = {
        "thesis": (
            build_thesis_derived_rows_from_dirs(thesis_dirs or [thesis_dir]),
            {
                "elapsed_seconds": "elapsed_seconds",
                "throughput_mib_per_s": "throughput_mib_per_s",
                "sync_wait_seconds": "sync_wait_seconds",
                "write_p95_us": "write_p95_us",
                "write_p99_us": "write_p99_us",
            },
        ),
        "realworld": (
            build_realworld_derived_rows_from_dirs(realworld_dirs or [realworld_dir]),
            {
                "elapsed_seconds": "elapsed_seconds",
                "throughput_mib_per_s": "throughput_mib_per_s",
                "sync_wait_seconds": "sync_wait_seconds",
                "write_p95_us": "write_p95_us",
                "write_p99_us": "write_p99_us",
            },
        ),
        "w4": (
            build_w4_derived_rows_from_dirs(w4_protocol_dirs or [w4_dir]),
            {
                "elapsed_seconds": "elapsed_seconds",
                "throughput_mib_per_s": "throughput_mib_per_s",
                "sync_wait_seconds": "sync_wait_seconds",
                "write_p95_us": "write_p95_us",
                "write_p99_us": "write_p99_us",
            },
        ),
    }
    samples: Dict[Tuple[str, str, str, str], List[float]] = defaultdict(list)
    for suite_name, (rows, field_map) in metric_sources.items():
        for row in rows:
            backend = str(row.get("backend") or "").strip()
            workload = str(row.get("workload") or "").strip()
            if not backend or not workload:
                continue
            if str(row.get("status") or "ok") not in ("", "ok", "SUCCESS", "PASS"):
                continue
            for metric_name, field_name in field_map.items():
                value = optional_float(row.get(field_name))
                if value is None:
                    continue
                samples[(suite_name, workload, backend, metric_name)].append(value)
    return samples


def build_d2_effect_rows(
    thesis_dir: pathlib.Path,
    realworld_dir: pathlib.Path,
    w4_dir: pathlib.Path,
) -> List[Tuple[str, ...]]:
    samples = collect_d2_raw_metric_samples(thesis_dir, realworld_dir, w4_dir)
    rows: List[Tuple[str, ...]] = []
    workloads = sorted({(suite, workload) for suite, workload, _, _ in samples.keys()})
    backend_pairs = (
        ("native_posix", "tachyon"),
        ("shm_only", "tachyon"),
    )
    key_metrics = ("elapsed_seconds", "throughput_mib_per_s", "sync_wait_seconds", "write_p95_us", "write_p99_us")
    for suite_name, workload in workloads:
        for metric_name in key_metrics:
            for baseline_backend, compared_backend in backend_pairs:
                sample_a = samples.get((suite_name, workload, baseline_backend, metric_name), [])
                sample_b = samples.get((suite_name, workload, compared_backend, metric_name), [])
                if not sample_a or not sample_b:
                    continue
                summary_a = stats_summary(sample_a)
                summary_b = stats_summary(sample_b)
                effect_size = cohen_d_from_samples(sample_a, sample_b)
                overlap = ci_overlap_ratio(
                    summary_a["ci95_lower"],
                    summary_a["ci95_upper"],
                    summary_b["ci95_lower"],
                    summary_b["ci95_upper"],
                )
                rows.append(
                    (
                        suite_name,
                        workload,
                        metric_name,
                        baseline_backend,
                        compared_backend,
                        str(len(sample_a)),
                        str(len(sample_b)),
                        format_num(summary_a["mean"], 6),
                        format_num(summary_b["mean"], 6),
                        format_num(summary_b["mean"] - summary_a["mean"], 6),
                        format_num(effect_size, 6),
                        effect_size_interpretation(effect_size),
                        format_num(overlap, 6),
                        format_num(welch_t_test_pvalue(sample_a, sample_b), 6),
                        significance_note_from_pvalue(welch_t_test_pvalue(sample_a, sample_b)),
                    )
                )
    return rows


def build_t4_fault_reliability_rows(
    scenario_run_map: Dict[str, Sequence[pathlib.Path]],
) -> List[Tuple[str, ...]]:
    def load_scenario_detail_result(scenario: Dict[str, Any]) -> Dict[str, Any]:
        decision_file = pathlib.Path(str(scenario.get("decision_file") or "").strip())
        if not decision_file.is_file():
            return {}
        detail_path = decision_file.resolve().parent / "result.json"
        if not detail_path.is_file():
            return {}
        return safe_load_json(detail_path)

    def is_known_invalid_reliability_entry(scenario: Dict[str, Any]) -> bool:
        scenario_result = str(scenario.get("scenario_result") or "").upper()
        kill_phase_triggered = str(scenario.get("kill_phase_triggered") or "")
        recover_result = str(scenario.get("recover_result") or "")
        final_result = str(scenario.get("final_result") or "").upper()
        if not (
            scenario_result == "FAIL"
            and recover_result == "not_started"
            and final_result == "FAIL"
        ):
            return False
        # Historical harness misses where the intended fault never materialized.
        if kill_phase_triggered == "not_triggered":
            return True
        detail = load_scenario_detail_result(scenario)
        dd_result = str((detail.get("dd") or {}).get("result") or "").strip()
        fault_payload = detail.get("fault") or {}
        fault_triggered = int(fault_payload.get("triggered") or 0)
        fault_observed_stage = str(
            fault_payload.get("observed_stage")
            or scenario.get("fault_observed_stage")
            or ""
        ).strip()
        return (
            dd_result == "exited_before_barrier_signal"
            and fault_triggered == 0
            and fault_observed_stage in ("", "NONE")
        )

    per_scenario: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for scenario_name, run_dirs in scenario_run_map.items():
        for run_dir in run_dirs:
            if not run_dir.is_dir() or not (run_dir / "result.json").is_file():
                continue
            for scenario in safe_load_json(run_dir / "result.json").get("scenarios", []):
                if str(scenario.get("scenario") or "").strip() != scenario_name:
                    continue
                if is_known_invalid_reliability_entry(scenario):
                    continue
                enriched = dict(scenario)
                enriched["matrix_run_id"] = run_dir.name
                per_scenario[scenario_name].append(enriched)

    rows: List[Tuple[str, ...]] = []
    for scenario_name in sorted(per_scenario):
        entries = per_scenario[scenario_name]
        total_runs = len(entries)
        pass_count = sum(1 for item in entries if str(item.get("scenario_result") or "").upper() == "PASS")
        fail_count = sum(1 for item in entries if str(item.get("scenario_result") or "").upper() == "FAIL")
        skip_count = sum(1 for item in entries if str(item.get("scenario_result") or "").upper() == "SKIP")
        stage_counts: Dict[str, int] = defaultdict(int)
        actual_results: Dict[str, int] = defaultdict(int)
        run_ids: List[str] = []
        for item in entries:
            run_ids.append(str(item.get("matrix_run_id") or ""))
            stage_counts[str(item.get("fault_stage") or "unknown")] += 1
            actual_results[derive_t4_ke6_actual_result(item)] += 1
        dominant_stage = max(stage_counts.items(), key=lambda kv: (kv[1], kv[0]))[0] if stage_counts else ""
        dominant_actual = max(actual_results.items(), key=lambda kv: (kv[1], kv[0]))[0] if actual_results else ""
        pass_rate = (pass_count / total_runs) if total_runs > 0 else None
        rows.append(
            (
                scenario_name,
                str(total_runs),
                str(pass_count),
                str(fail_count),
                str(skip_count),
                format_num(pass_rate, 6),
                dominant_stage,
                dominant_actual,
                "; ".join(run_ids),
            )
        )
    return rows


def discover_t4_reliability_scenario_runs() -> Dict[str, Sequence[pathlib.Path]]:
    discovered: Dict[str, List[pathlib.Path]] = defaultdict(list)
    ke6_dirs = discover_child_dirs_with_file(DEFAULT_RUNTIME_KE6_SEARCH_ROOT, "result.json", T4_KE6_PREFIXES)
    for run_dir in ke6_dirs:
        payload = safe_load_json(run_dir / "result.json")
        scenarios = payload.get("scenarios") or []
        seen_for_run: set[str] = set()
        for scenario in scenarios:
            scenario_name = str(scenario.get("scenario") or "").strip()
            if scenario_name not in T4_KE6_PRODUCT_SCENARIO_SET or scenario_name in seen_for_run:
                continue
            discovered[scenario_name].append(run_dir)
            seen_for_run.add(scenario_name)
    return {key: tuple(value) for key, value in discovered.items()}


DEFAULT_T4_RELIABILITY_SCENARIO_RUNS: Optional[Dict[str, Sequence[pathlib.Path]]] = None


def get_default_t4_reliability_scenario_runs() -> Dict[str, Sequence[pathlib.Path]]:
    global DEFAULT_T4_RELIABILITY_SCENARIO_RUNS
    if DEFAULT_T4_RELIABILITY_SCENARIO_RUNS is None:
        DEFAULT_T4_RELIABILITY_SCENARIO_RUNS = discover_t4_reliability_scenario_runs()
    return DEFAULT_T4_RELIABILITY_SCENARIO_RUNS


def restore_t4_outputs_from_archive(output_dir: pathlib.Path, archive_path: pathlib.Path) -> List[str]:
    restored: List[str] = []
    wanted_data = (
        "tables/T4_recovery_phase_matrix.csv",
        "tables/T4_ke6_fault_matrix.csv",
        "data/D4_recovery_contract_summary.csv",
        "data/F20_fault_injection_timeline.csv",
        "data/F21_recovery_convergence_timeline.csv",
        "data/F25_recovery_stage_durations.csv",
    )
    wanted_figures = (
        "figures/x5_ke6_fault_heatmap.svg",
        "figures/f20_fault_injection_timeline.svg",
        "figures/f21_recovery_convergence.svg",
        "figures/f25_recovery_stage_durations.svg",
    )
    wanted = (*wanted_data, *(wanted_figures if WRITE_AUXILIARY_PAPER_FIGURES else ()))
    for relative_path in wanted:
        try:
            content = extract_archived_bundle_text(archive_path, relative_path)
        except (FileNotFoundError, OSError, subprocess.CalledProcessError):
            continue
        destination = output_dir / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
        restored.append(relative_path)
    return restored


def restore_outputs_from_archives(output_dir: pathlib.Path, relative_paths: Sequence[str]) -> List[str]:
    restored: List[str] = []
    for relative_path in relative_paths:
        destination = output_dir / relative_path
        if destination.is_file():
            continue
        for archive_path in archived_supplement_bundle_candidates():
            try:
                content = extract_archived_bundle_text(archive_path, relative_path)
            except (FileNotFoundError, OSError, subprocess.CalledProcessError):
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(content, encoding="utf-8")
            restored.append(relative_path)
            break
    return restored


def include_existing_figure_paths(output_dir: pathlib.Path, figure_paths: List[str]) -> None:
    seen = {
        output_relative_reference(output_dir, path)
        for path in figure_paths
    }
    for path in sorted((output_dir / "figures").glob("*.svg")):
        relative_path = bundle_relpath(output_dir, path)
        if relative_path in seen or relative_path in EXCLUDED_PAPER_FIGURE_SET:
            continue
        figure_paths.append(relative_path)
        seen.add(relative_path)


def load_w4_matrix_rows(matrix_dir: pathlib.Path) -> List[Dict[str, str]]:
    results_path = matrix_dir / "results.csv"
    if results_path.is_file():
        rows = safe_read_csv_rows(results_path)
        for row in rows:
            row.setdefault("result_csv", str(results_path))
        return rows
    rows: List[Dict[str, str]] = []
    for result_csv in sorted(matrix_dir.glob("suite_runs/w4/*/results.csv")):
        file_rows = safe_read_csv_rows(result_csv)
        for row in file_rows:
            row.setdefault("result_csv", str(result_csv))
        rows.extend(file_rows)
    return rows


def w4_case_label(row: Dict[str, str]) -> str:
    workload = str(row.get("workload") or "").strip()
    image_bytes = optional_int(row.get("image_bytes")) or 0
    update_bytes = optional_int(row.get("update_bytes")) or 0
    update_count = optional_int(row.get("update_count")) or 0
    flush_interval_ops = optional_int(row.get("flush_interval_ops")) or 0
    block_bytes = optional_int(row.get("block_bytes")) or 0
    header_interval = optional_int(row.get("header_update_interval_bytes")) or 0
    return (
        f"{workload} | image={format_bytes_label(image_bytes)} | block={format_bytes_label(block_bytes)} | "
        f"header={format_bytes_label(header_interval)} | flush={flush_interval_ops} | "
        f"update={format_bytes_label(update_bytes)} x {update_count}"
    )


def w4_parameter_matrix_refresh_dirs() -> Dict[str, pathlib.Path]:
    return {
        "paper_w4_create_v1": DEFAULT_W4_MATRIX_CREATE_TACHYON_REFRESH_DIR,
        "paper_w4_update_v1": DEFAULT_W4_MATRIX_UPDATE_TACHYON_REFRESH_DIR,
    }


def merge_w4_matrix_rows_with_tachyon_refresh(
    profile_name: str,
    base_rows: Sequence[Dict[str, str]],
) -> List[Dict[str, str]]:
    merged: Dict[Tuple[str, str], Dict[str, str]] = {}
    for row in base_rows:
        case_label = w4_case_label(row)
        backend = str(row.get("backend") or "").strip()
        if not backend:
            continue
        merged[(case_label, backend)] = dict(row)

    refresh_dir = w4_parameter_matrix_refresh_dirs().get(profile_name)
    if refresh_dir and refresh_dir.is_dir():
        for row in load_w4_matrix_rows(refresh_dir):
            backend = str(row.get("backend") or "").strip()
            if backend != "tachyon":
                continue
            case_label = w4_case_label(row)
            merged[(case_label, backend)] = dict(row)

    ordered_rows: List[Dict[str, str]] = []
    for case_label in sorted({key[0] for key in merged.keys()}):
        for backend in W4_PARAMETER_MATRIX_BACKEND_ORDER:
            row = merged.get((case_label, backend))
            if row is not None:
                ordered_rows.append(row)
    return ordered_rows


def build_w4_parameter_matrix_rows() -> List[Tuple[str, ...]]:
    rows: List[Tuple[str, ...]] = []
    for profile_name, matrix_dir in (
        ("paper_w4_create_v1", DEFAULT_W4_MATRIX_CREATE_DIR),
        ("paper_w4_update_v1", DEFAULT_W4_MATRIX_UPDATE_DIR),
    ):
        if not matrix_dir.is_dir():
            continue
        merged_rows = merge_w4_matrix_rows_with_tachyon_refresh(
            profile_name,
            load_w4_matrix_rows(matrix_dir),
        )
        for row in merged_rows:
            backend = str(row.get("backend") or "").strip()
            workload = str(row.get("workload") or "").strip()
            if not backend or not workload:
                continue
            elapsed = optional_float(row.get("elapsed_seconds"))
            throughput = optional_float(
                row.get("throughput_mib_per_s")
                or row.get("write_stage_throughput_mib_per_s")
                or row.get("application_write_throughput_mib_per_s")
            )
            sync_wait = (optional_float(row.get("flush_seconds")) or 0.0) + (optional_float(row.get("close_seconds")) or 0.0)
            error_text = str(row.get("error") or "")
            failure_class = ""
            if str(row.get("status") or "").lower() != "ok":
                if "Data mismatch" in error_text:
                    failure_class = "correctness_fail"
                elif (
                    "fits_flush_file failed with status 106" in error_text
                    or "ffflus could not reopen the current HDU" in error_text
                ):
                    failure_class = "flush_reopen_fail"
                elif "fail_wait" in error_text or "Memory Pool Full" in error_text or "Resource temporarily unavailable" in error_text:
                    failure_class = "capacity_fail"
                else:
                    failure_class = "runtime_fail"
            rows.append(
                (
                    profile_name,
                    workload,
                    backend,
                    w4_case_label(row),
                    row.get("image_bytes", ""),
                    row.get("block_bytes", ""),
                    row.get("header_update_interval_bytes", ""),
                    row.get("flush_interval_ops", ""),
                    row.get("update_bytes", ""),
                    row.get("update_count", ""),
                    str(row.get("status") or ""),
                    failure_class,
                    format_num(elapsed, 6),
                    format_num(throughput, 6),
                    format_num(sync_wait, 6),
                    format_num(optional_float(row.get("write_p95_us")), 6),
                    format_num(optional_float(row.get("write_p99_us")), 6),
                    relpath(resolve_artifact_path(row.get("result_csv"), base_dir=matrix_dir)) if row.get("result_csv") else relpath(matrix_dir),
                )
            )
    return rows


def build_t4_recovery_rows(recovery_dir: pathlib.Path) -> List[Tuple[Any, ...]]:
    if not recovery_dir.is_dir():
        return []
    result = load_json(recovery_dir / "result.json")
    target = result["target_file"]
    phase_rows = []
    for phase in result["phase_snapshots"]:
        snap_path = resolve_run_artifact_path(phase["path"], run_dir=recovery_dir, fallback_subdir="phase_snapshots")
        snap = load_json(snap_path)
        tracked = next((row for row in snap["tracked_files"] if row["filename"] == target), None)
        if tracked is None:
            continue
        phase_rows.append(
            (
                phase["phase"],
                snap["session_id"],
                snap["system_state"]["name"],
                tracked["sync_request_seq"],
                tracked["sync_ack_seq"],
                tracked["sync_ack_errno"],
                tracked["resident_pages"],
                tracked["dirty_pages"],
                tracked["pinned_pages"],
                tracked["max_write_epoch"],
                tracked["max_committed_epoch"],
                int(tracked["dirty_orphan"]),
                result["object_verification"]["length_expected"],
                result["object_verification"]["length_recovered"],
                int(result["object_verification"]["hash_match"]),
            )
        )
    return phase_rows


def build_t4_ke6_rows(ke6_dir: pathlib.Path) -> List[Tuple[Any, ...]]:
    if not ke6_dir.is_dir():
        return []
    rows = []
    for scenario in load_t4_ke6_product_scenarios(ke6_dir):
        run_dir = pathlib.Path(scenario["decision_file"]).resolve().parent
        scenario_result = load_json(run_dir / "result.json") if (run_dir / "result.json").is_file() else {}
        fault_phase_name, fault_snapshot, fault_file = select_fault_time_snapshot(scenario_result, run_dir)
        actual_result = derive_t4_ke6_actual_result(scenario)
        rows.append(
            (
                scenario["scenario"],
                scenario["kill_phase_requested"],
                scenario["kill_phase_triggered"],
                scenario["kill_phase_gate_ok"],
                scenario["fault_class"],
                scenario["fault_stage"],
                T4_KE6_EXPECTED_RESULTS.get(scenario["scenario"], "unspecified"),
                actual_result,
                scenario["recover_result"],
                scenario["final_result"],
                scenario["fault_observed_stage"],
                fault_phase_name,
                fault_snapshot.get("system_state", {}).get("name", ""),
                fault_snapshot.get("session_id", ""),
                fault_file.get("sync_request_seq", ""),
                fault_file.get("sync_ack_seq", ""),
                fault_file.get("sync_ack_errno", ""),
                fault_file.get("max_write_epoch", ""),
                fault_file.get("max_committed_epoch", ""),
                fault_file.get("dirty_pages", ""),
                fault_file.get("pinned_pages", ""),
                int(bool(fault_file["dirty_orphan"])) if "dirty_orphan" in fault_file else "",
                scenario["session_id_before"],
                scenario["session_id_after_kill"],
                scenario["session_id_after_recover"],
                scenario["session_id_after_restart_ready"],
                scenario["scenario_result"],
                scenario["phase_snapshots_dir"],
            )
        )
    return rows


def select_fault_time_snapshot(run_result: Dict[str, Any], run_dir: pathlib.Path) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    target_file = str(run_result.get("target_file") or "").strip()
    snapshot_paths = {
        str(item.get("phase") or "").strip(): resolve_run_artifact_path(
            item.get("path"),
            run_dir=run_dir,
            fallback_subdir="phase_snapshots",
        )
        for item in (run_result.get("phase_snapshots") or [])
        if str(item.get("phase") or "").strip() and str(item.get("path") or "").strip()
    }
    for phase_name in ("after_kill", "before_kill"):
        path = snapshot_paths.get(phase_name)
        if not path or not path.is_file():
            continue
        snapshot = load_json(path)
        return phase_name, snapshot, select_fault_time_file(snapshot, target_file)
    return "", {}, {}


def select_fault_time_file(snapshot: Dict[str, Any], target_file: str) -> Dict[str, Any]:
    tracked_files = snapshot.get("tracked_files") or []
    if target_file:
        for row in tracked_files:
            if str(row.get("filename") or "").strip() == target_file:
                return row
        target_name = pathlib.Path(target_file).name
        for row in tracked_files:
            if pathlib.Path(str(row.get("filename") or "")).name == target_name:
                return row
    return {}


def build_t6_rows(ke6_dir: pathlib.Path,
                  fluctuation_dir: pathlib.Path) -> List[Tuple[str, str, str, str, str, str]]:
    ke6_available = ke6_dir.is_dir() and (ke6_dir / "result.json").is_file()
    fluctuation_available = fluctuation_dir.is_dir() and (fluctuation_dir / "decision.out").is_file()
    ke6_summary = format_t4_ke6_product_summary(ke6_dir) if ke6_available else "本机未提供 KE6 本地证据"
    ke6_run_id = ke6_dir.name if ke6_available else "KE6_UNAVAILABLE"
    fluctuation_run_id = fluctuation_dir.name if fluctuation_available else "BACKEND_FLUCTUATION_UNAVAILABLE"
    stage_confirmation_evidence = (
        f"paper_t4_smoke_20260416_e; {ke6_run_id} (product-scope KE6: {ke6_summary})"
        if ke6_available
        else "本机缺少 recovery/KE6 本地证据；该项需使用已归档 bundle 或补跑证据"
    )
    confirmed_version_evidence = (
        "paper_t4_smoke_20260416_e; docs/formal/H5I_SPEC.md"
        if ke6_available
        else "本机缺少 recovery 本地证据；formal/spec 仍在，但恢复实测证据未随本机保留"
    )
    benefit_boundary_evidence = (
        f"bpv1_full_after_off_fix_20260415 working-set 轴 + LT2 stage-length runs + paper_f5_syncfreq_v2/v3 同步频率轴 + {fluctuation_run_id} backend fluctuation 轴 + X8_workingset_sync_heatmap.csv + x8_workingset_sync_heatmap.svg"
        if fluctuation_available
        else "bpv1_full_after_off_fix_20260415 working-set 轴 + paper_f5_syncfreq_v2/v3 同步频率轴 + X8_workingset_sync_heatmap.csv + x8_workingset_sync_heatmap.svg；backend fluctuation/部分 LT2 本地证据当前机器未保留"
    )
    return [
        ("前端接纳语义", "架构规格 + 白盒测试", "第3/4章", "F2/T6", "已支撑", "docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md; tests/internal/test_sync_barrier_recovery.cpp"),
        ("局部可见性", "架构规格 + 白盒测试", "第3/4章", "F2/F3/T6", "已支撑", "docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md; tests/internal/test_overlay_read_visibility.cpp"),
        ("阶段确认语义", "恢复证据 + KE6 matrix", "第4章", "T4/F3/T6", "已支撑", stage_confirmation_evidence),
        ("已确认版本安全", "恢复证据 + formal/spec", "第4章", "T4/F3/T6", "已支撑", confirmed_version_evidence),
        (
            "性能收益区间",
            "主结果表 + 性能图组",
            "第5章",
            "T3/F4/T6",
            "已支撑",
            f"{DEFAULT_THESIS_DIR.name} + {DEFAULT_REALWORLD_DIR.name} + {DEFAULT_W4_DIR.name}",
        ),
        (
            "收益边界",
            "边界趋势图 + 联合 sweep",
            "第5/6章",
            "F5/X8/T6",
            "已支撑",
            benefit_boundary_evidence,
        ),
    ]


def copy_file(src: pathlib.Path, dst: pathlib.Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


CONCEPT_NODE_FILL = "#fffefb"
CONCEPT_NODE_STROKE = "#d8d1c7"
CONCEPT_TEXT_FILL = "#0f172a"
CONCEPT_ARROW = "#64748b"
PAPER_BW_BLACK = "#000000"
PAPER_BW_WHITE = "#ffffff"


def append_svg_title_block(lines: List[str],
                           width: float,
                           title: str,
                           *,
                           subtitle: str = "") -> None:
    lines.append(
        f'<text x="{width / 2:.1f}" y="{FIGURE_TITLE_Y_COMPACT}" text-anchor="middle" '
        f'font-size="{FIGURE_TITLE_FONT_SIZE}" font-family="{TITLE_FONT_FAMILY}">{svg_escape(title)}</text>'
    )
    if subtitle:
        lines.append(
            f'<text x="{width / 2:.1f}" y="{FIGURE_SUBTITLE_Y_COMPACT}" text-anchor="middle" '
            f'font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(subtitle)}</text>'
        )


def concept_canvas(title: str,
                   width: int,
                   height: int,
                   subtitle: str = "",
                   *,
                   background_fill: str = "#fffdf8") -> List[str]:
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        f'<rect width="100%" height="100%" fill="{background_fill}"/>',
    ]
    append_svg_title_block(lines, width, strip_figure_prefix(title), subtitle=subtitle)
    return lines


def add_multiline_text(lines: List[str],
                       x: float,
                       y: float,
                       text: str,
                       *,
                       font_size: int = 13,
                       line_gap: float = 17.0,
                       anchor: str = "middle",
                       fill: str = CONCEPT_TEXT_FILL,
                       weight: str = "") -> None:
    parts = [part.strip() for part in str(text).split("\n")]
    start_y = y - (len(parts) - 1) * line_gap / 2.0
    weight_attr = f' font-weight="{weight}"' if weight else ""
    for idx, part in enumerate(parts):
        lines.append(
            f'<text x="{x:.1f}" y="{start_y + idx * line_gap:.1f}" text-anchor="{anchor}" font-size="{font_size}" font-family="{BODY_FONT_FAMILY}" fill="{fill}"{weight_attr}>{svg_escape(part)}</text>'
        )


def add_card(lines: List[str],
             node: Dict[str, Any],
             *,
             default_fill: str = CONCEPT_NODE_FILL,
             default_stroke: str = CONCEPT_NODE_STROKE,
             default_text_fill: str = CONCEPT_TEXT_FILL) -> None:
    x = float(node["x"])
    y = float(node["y"])
    w = float(node["w"])
    h = float(node["h"])
    fill = str(node.get("fill") or default_fill)
    stroke = str(node.get("stroke") or default_stroke)
    stroke_width = float(node.get("stroke_width", 1.4))
    rx = float(node.get("rx", 12))
    lines.append(
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx:.1f}" fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:.1f}"/>'
    )
    add_multiline_text(
        lines,
        x + w / 2.0,
        y + h / 2.0 + 4.0,
        str(node.get("label") or node.get("id") or ""),
        font_size=int(node.get("font_size", 13)),
        line_gap=float(node.get("line_gap", 19.0)),
        fill=str(node.get("text_fill") or default_text_fill),
        weight=str(node.get("weight") or ""),
    )


def node_anchor(node: Dict[str, Any], side: str) -> Tuple[float, float]:
    x = float(node["x"])
    y = float(node["y"])
    w = float(node["w"])
    h = float(node["h"])
    if side == "left":
        return x, y + h / 2.0
    if side == "right":
        return x + w, y + h / 2.0
    if side == "top":
        return x + w / 2.0, y
    if side == "bottom":
        return x + w / 2.0, y + h
    return x + w / 2.0, y + h / 2.0


def inferred_anchors(src: Dict[str, Any], dst: Dict[str, Any]) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    sx = float(src["x"]) + float(src["w"]) / 2.0
    sy = float(src["y"]) + float(src["h"]) / 2.0
    dx = float(dst["x"]) + float(dst["w"]) / 2.0
    dy = float(dst["y"]) + float(dst["h"]) / 2.0
    if abs(dx - sx) >= abs(dy - sy):
        if dx >= sx:
            return node_anchor(src, "right"), node_anchor(dst, "left")
        return node_anchor(src, "left"), node_anchor(dst, "right")
    if dy >= sy:
        return node_anchor(src, "bottom"), node_anchor(dst, "top")
    return node_anchor(src, "top"), node_anchor(dst, "bottom")


def add_arrow_head(lines: List[str], x1: float, y1: float, x2: float, y2: float, color: str) -> None:
    angle = math.atan2(y2 - y1, x2 - x1)
    head = 9.0
    spread = 0.52
    p1 = (x2 - head * math.cos(angle - spread), y2 - head * math.sin(angle - spread))
    p2 = (x2 - head * math.cos(angle + spread), y2 - head * math.sin(angle + spread))
    lines.append(
        f'<polygon points="{x2:.1f},{y2:.1f} {p1[0]:.1f},{p1[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}" fill="{color}"/>'
    )


def add_arrow(lines: List[str],
              x1: float,
              y1: float,
              x2: float,
              y2: float,
              *,
              label: str = "",
              color: str = CONCEPT_ARROW,
              stroke_width: float = 1.8,
              dashed: bool = False) -> None:
    dash = ' stroke-dasharray="6 4"' if dashed else ""
    lines.append(
        f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" stroke-width="{stroke_width:.1f}"{dash}/>'
    )
    add_arrow_head(lines, x1, y1, x2, y2, color)
    if label:
        add_multiline_text(
            lines,
            (x1 + x2) / 2.0,
            (y1 + y2) / 2.0 - 8.0,
            label,
            font_size=11,
            line_gap=14.0,
            fill=color,
        )


def add_polyline_arrow(lines: List[str],
                       points: Sequence[Tuple[float, float]],
                       *,
                       label: str = "",
                       color: str = CONCEPT_ARROW,
                       stroke_width: float = 1.8,
                       dashed: bool = False) -> None:
    if len(points) < 2:
        return
    dash = ' stroke-dasharray="6 4"' if dashed else ""
    path = " ".join(f"{'M' if idx == 0 else 'L'} {x:.1f} {y:.1f}" for idx, (x, y) in enumerate(points))
    lines.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{stroke_width:.1f}"{dash}/>')
    add_arrow_head(lines, points[-2][0], points[-2][1], points[-1][0], points[-1][1], color)
    if label:
        mid = points[len(points) // 2]
        add_multiline_text(lines, mid[0], mid[1] - 8.0, label, font_size=11, line_gap=14.0, fill=color)


def svg_flow_figure(title: str,
                    nodes: Sequence[Dict[str, Any]],
                    edges: Sequence[Dict[str, Any]],
                    *,
                    width: int = 1180,
                    height: int = 520,
                    subtitle: str = "",
                    groups: Sequence[Dict[str, Any]] = (),
                    background_fill: str = "#fffdf8",
                    default_node_fill: str = CONCEPT_NODE_FILL,
                    default_node_stroke: str = CONCEPT_NODE_STROKE,
                    default_text_fill: str = CONCEPT_TEXT_FILL,
                    default_arrow_color: str = CONCEPT_ARROW) -> str:
    lines = concept_canvas(title, width, height, subtitle, background_fill=background_fill)
    node_map = {str(node["id"]): node for node in nodes}
    for group in groups:
        x = float(group["x"])
        y = float(group["y"])
        w = float(group["w"])
        h = float(group["h"])
        fill = str(group.get("fill") or "#f8fafc")
        stroke = str(group.get("stroke") or "#d8d1c7")
        lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="16" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>')
        add_multiline_text(
            lines,
            x + w / 2.0,
            y + 24.0,
            str(group.get("label") or ""),
            font_size=14,
            line_gap=16.0,
            fill=str(group.get("text_fill") or "#334155"),
            weight="600",
        )
    for edge in edges:
        if "points" in edge:
            add_polyline_arrow(
                lines,
                [(float(x), float(y)) for x, y in edge["points"]],
                label=str(edge.get("label") or ""),
                color=str(edge.get("color") or default_arrow_color),
                stroke_width=float(edge.get("stroke_width", 1.8)),
                dashed=bool(edge.get("dashed", False)),
            )
            continue
        src = node_map[str(edge["from"])]
        dst = node_map[str(edge["to"])]
        if edge.get("from_side") and edge.get("to_side"):
            start = node_anchor(src, str(edge["from_side"]))
            end = node_anchor(dst, str(edge["to_side"]))
        else:
            start, end = inferred_anchors(src, dst)
        add_arrow(
            lines,
            start[0],
            start[1],
            end[0],
            end[1],
            label=str(edge.get("label") or ""),
            color=str(edge.get("color") or default_arrow_color),
            stroke_width=float(edge.get("stroke_width", 1.8)),
            dashed=bool(edge.get("dashed", False)),
        )
    for node in nodes:
        add_card(
            lines,
            node,
            default_fill=default_node_fill,
            default_stroke=default_node_stroke,
            default_text_fill=default_text_fill,
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_sequence_figure(title: str,
                        participants: Sequence[Tuple[str, str]],
                        messages: Sequence[Dict[str, Any]],
                        *,
                        sections: Sequence[Dict[str, Any]] = (),
                        width: int = 1360,
                        row_h: int = 44,
                        participant_box_w: int = 120,
                        side_visual_margin: int = 124) -> str:
    participant_box_half_w = participant_box_w / 2.0
    margin_l = participant_box_half_w + side_visual_margin
    margin_r = participant_box_half_w + side_visual_margin
    participant_y = 82
    first_msg_y = 148
    height = first_msg_y + max(1, len(messages)) * row_h + 70
    lines = concept_canvas(title, width, height)
    lane_w = (width - margin_l - margin_r) / max(1, len(participants) - 1)
    x_by_id = {pid: margin_l + idx * lane_w for idx, (pid, _) in enumerate(participants)}
    participant_ids = [pid for pid, _ in participants]
    rightmost_pid = participant_ids[-1] if participant_ids else ""
    leftmost_pid = participant_ids[0] if participant_ids else ""
    for section in sections:
        start = int(section["start"])
        end = int(section["end"])
        y = first_msg_y + start * row_h - 24
        h = (end - start + 1) * row_h + 10
        fill = str(section.get("fill") or "#f8fafc")
        lines.append(f'<rect x="{margin_l - 34:.1f}" y="{y:.1f}" width="{width - margin_l - margin_r + 68:.1f}" height="{h:.1f}" rx="14" fill="{fill}" stroke="#e2ddd5"/>')
        add_multiline_text(
            lines,
            margin_l - 22.0,
            y + 24.0,
            str(section.get("label") or ""),
            font_size=12,
            line_gap=15.0,
            anchor="start",
            fill="#334155",
            weight="600",
        )
    lane_bottom = first_msg_y + max(1, len(messages)) * row_h + 16
    for pid, label in participants:
        x = x_by_id[pid]
        lines.append(f'<line x1="{x:.1f}" y1="{participant_y + 28:.1f}" x2="{x:.1f}" y2="{lane_bottom:.1f}" stroke="#d8d1c7" stroke-width="1.2" stroke-dasharray="5 5"/>')
        lines.append(
            f'<rect x="{x - participant_box_half_w:.1f}" y="{participant_y - 24:.1f}" '
            f'width="{participant_box_w}" height="40" rx="12" fill="#fffefb" stroke="#d8d1c7"/>'
        )
        add_multiline_text(lines, x, participant_y + 1.0, label, font_size=12, line_gap=15.0)
    for idx, message in enumerate(messages):
        y = first_msg_y + idx * row_h
        src = str(message["from"])
        dst = str(message["to"])
        label = str(message.get("label") or "")
        color = str(message.get("color") or CONCEPT_ARROW)
        dashed = bool(message.get("dashed", False))
        if src == dst:
            x = x_by_id[src]
            box_w = 168
            if src == rightmost_pid:
                box_x = x - 28 - box_w
            elif src == leftmost_pid:
                box_x = x + 28
            else:
                box_x = x + 24
            lines.append(f'<rect x="{box_x:.1f}" y="{y - 16:.1f}" width="{box_w}" height="28" rx="10" fill="#fffefb" stroke="#d8d1c7"/>')
            add_multiline_text(lines, box_x + box_w / 2.0, y + 3.0, label, font_size=11, line_gap=14.0)
            continue
        x1 = x_by_id[src]
        x2 = x_by_id[dst]
        pad = 18 if x2 >= x1 else -18
        add_arrow(
            lines,
            x1 + pad,
            y,
            x2 - pad,
            y,
            label=label,
            color=color,
            dashed=dashed,
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_f2_write_confirmation_lifecycle_figure() -> str:
    return svg_flow_figure(
        "F2 写入与确认生命周期",
        [
            {
                "id": "app_write",
                "label": "应用写入\nwrite / pwrite",
                "x": 70,
                "y": 155,
                "w": 150,
                "h": 70,
                "fill": "#eff6ff",
            },
            {
                "id": "admit",
                "label": "前台接纳\n返回前进入本地受管状态",
                "x": 288,
                "y": 145,
                "w": 205,
                "h": 90,
                "fill": "#ecfdf5",
                "weight": "600",
            },
            {
                "id": "pending",
                "label": "待写回状态\n写版本与文件大小已推进",
                "x": 565,
                "y": 145,
                "w": 205,
                "h": 90,
                "fill": "#fef3c7",
            },
            {
                "id": "upload",
                "label": "后台上传\n整理区间并提交对象",
                "x": 842,
                "y": 145,
                "w": 205,
                "h": 90,
                "fill": "#dbeafe",
            },
            {
                "id": "sync",
                "label": "阶段同步或关闭\n请求当前阶段收敛",
                "x": 288,
                "y": 360,
                "w": 205,
                "h": 90,
                "fill": "#fff7ed",
            },
            {
                "id": "confirmed",
                "label": "确认边界推进\n当前阶段成为确认版本",
                "x": 565,
                "y": 360,
                "w": 205,
                "h": 90,
                "fill": "#ede9fe",
                "weight": "600",
            },
            {
                "id": "recover",
                "label": "故障恢复\n回到最近确认版本",
                "x": 842,
                "y": 360,
                "w": 205,
                "h": 90,
                "fill": "#fee2e2",
            },
            {
                "id": "consume",
                "label": "下游读取或校验\n依赖已确认边界",
                "x": 1115,
                "y": 360,
                "w": 205,
                "h": 90,
                "fill": "#f8fafc",
            },
        ],
        [
            {"from": "app_write", "to": "admit", "label": "文件接口调用"},
            {"from": "admit", "to": "pending", "label": "写事件入队"},
            {"from": "pending", "to": "upload", "label": "异步写回"},
            {
                "from": "admit",
                "to": "app_write",
                "label": "前台返回",
                "dashed": True,
                "color": "#0f766e",
            },
            {"from": "app_write", "to": "sync", "label": "阶段边界"},
            {"from": "sync", "to": "confirmed", "label": "等待后台收敛"},
            {"from": "upload", "to": "confirmed", "label": "对象提交完成"},
            {
                "from": "confirmed",
                "to": "admit",
                "label": "下一阶段继续改写",
                "dashed": True,
                "color": "#0f766e",
            },
            {"from": "confirmed", "to": "recover", "label": "恢复锚点"},
            {"from": "confirmed", "to": "consume", "label": "确认后可见"},
            {
                "from": "recover",
                "to": "admit",
                "label": "恢复可写状态",
                "dashed": True,
                "color": "#0f766e",
            },
        ],
        width=1390,
        height=550,
        subtitle="前台返回表示本地接纳；阶段同步把后台收敛转化为可恢复的确认边界",
        groups=[
            {"x": 46, "y": 108, "w": 1030, "h": 170, "label": "写入关键路径：接纳与异步写回", "fill": "#f8fafc"},
            {"x": 248, "y": 320, "w": 1110, "h": 170, "label": "阶段边界：确认、恢复与下游消费", "fill": "#fffdf8"},
        ],
    )


def generate_f2_write_confirmation_lifecycle(output_dir: pathlib.Path) -> List[str]:
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    path = figures_dir / "f2_write_confirmation_lifecycle.svg"
    write_text(path, svg_f2_write_confirmation_lifecycle_figure())
    return [relpath(path)]


def generate_f123_sources(output_dir: pathlib.Path, *, write_auxiliary_figures: bool = True) -> List[str]:
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    f1 = svg_flow_figure(
        "F1 系统总体架构图",
        [
            {
                "id": "app",
                "label": "文件型科学应用\nCFITSIO 等",
                "x": 70,
                "y": 210,
                "w": 185,
                "h": 72,
                "fill": PAPER_BW_WHITE,
                "stroke": PAPER_BW_BLACK,
                "stroke_width": 2.4,
                "rx": 4,
            },
            {
                "id": "gateway",
                "label": "文件接口网关\nTachyon",
                "x": 330,
                "y": 210,
                "w": 180,
                "h": 72,
                "fill": PAPER_BW_WHITE,
                "stroke": PAPER_BW_BLACK,
                "stroke_width": 3.0,
                "rx": 4,
                "weight": "700",
            },
            {
                "id": "pool",
                "label": "前台共享页池\n快速接纳写入",
                "x": 590,
                "y": 138,
                "w": 190,
                "h": 76,
                "fill": PAPER_BW_WHITE,
                "stroke": PAPER_BW_BLACK,
                "stroke_width": 2.4,
                "rx": 4,
            },
            {
                "id": "worker",
                "label": "后台写回服务\n异步整理与提交",
                "x": 850,
                "y": 138,
                "w": 190,
                "h": 76,
                "fill": PAPER_BW_WHITE,
                "stroke": PAPER_BW_BLACK,
                "stroke_width": 2.4,
                "rx": 4,
            },
            {
                "id": "store",
                "label": "S3 对象存储\n低成本与可扩展容量",
                "x": 590,
                "y": 308,
                "w": 220,
                "h": 78,
                "fill": PAPER_BW_WHITE,
                "stroke": PAPER_BW_BLACK,
                "stroke_width": 2.4,
                "rx": 4,
            },
            {
                "id": "recover",
                "label": "恢复与校验工具\n回到最近确认版本",
                "x": 880,
                "y": 308,
                "w": 220,
                "h": 78,
                "fill": PAPER_BW_WHITE,
                "stroke": PAPER_BW_BLACK,
                "stroke_width": 2.4,
                "rx": 4,
            },
        ],
        [
            {"from": "app", "to": "gateway", "label": "文件读写请求", "color": PAPER_BW_BLACK, "stroke_width": 2.6},
            {"from": "gateway", "to": "pool", "label": "前台接纳", "color": PAPER_BW_BLACK, "stroke_width": 2.6},
            {"from": "pool", "to": "worker", "label": "后台事件", "color": PAPER_BW_BLACK, "stroke_width": 2.6},
            {"from": "worker", "to": "store", "color": PAPER_BW_BLACK, "stroke_width": 2.6},
            {"from": "gateway", "to": "store", "label": "对象访问", "dashed": True, "color": PAPER_BW_BLACK, "stroke_width": 2.4},
            {"from": "recover", "to": "pool", "color": PAPER_BW_BLACK, "stroke_width": 2.4},
            {"from": "recover", "to": "store", "color": PAPER_BW_BLACK, "stroke_width": 2.4},
        ],
        height=500,
        background_fill=PAPER_BW_WHITE,
        default_node_fill=PAPER_BW_WHITE,
        default_node_stroke=PAPER_BW_BLACK,
        default_text_fill=PAPER_BW_BLACK,
        default_arrow_color=PAPER_BW_BLACK,
    )
    f2 = svg_sequence_figure(
        "F2 写路径时序图",
        [("app", "应用"), ("gateway", "文件接口网关"), ("meta", "文件状态"), ("ring", "事件队列"), ("worker", "后台写回")],
        [
            {"from": "app", "to": "gateway", "label": "写入 / 同步 / 关闭"},
            {"from": "gateway", "to": "meta", "label": "定位或分配页面"},
            {"from": "gateway", "to": "meta", "label": "推进写版本与文件大小"},
            {"from": "gateway", "to": "ring", "label": "写入事件队列"},
            {"from": "worker", "to": "ring", "label": "取出后台事件"},
            {"from": "worker", "to": "worker", "label": "整理区间并上传"},
            {"from": "worker", "to": "meta", "label": "推进确认序列 / 发布可见版本"},
            {"from": "gateway", "to": "app", "label": "返回成功或错误", "dashed": True, "color": "#0f766e"},
        ],
    )
    f3 = svg_flow_figure(
        "F3 恢复流程图",
        [
            {"id": "crash", "label": "后台失联\n或前台异常退出", "x": 52, "y": 215, "w": 160, "h": 72, "fill": "#fee2e2"},
            {"id": "detect", "label": "发现共享状态\n存在未完成写入", "x": 250, "y": 215, "w": 170, "h": 72},
            {"id": "freeze", "label": "冻结写入边界\n保留最近确认点", "x": 460, "y": 215, "w": 170, "h": 72, "fill": "#fef3c7"},
            {"id": "sweep", "label": "清理未确认页面\n保留可恢复版本", "x": 670, "y": 215, "w": 178, "h": 72, "fill": "#ecfdf5"},
            {"id": "restart", "label": "重启后台服务", "x": 888, "y": 215, "w": 145, "h": 72},
            {"id": "ready", "label": "恢复可写状态", "x": 1070, "y": 215, "w": 150, "h": 72, "fill": "#dbeafe"},
        ],
        [
            {"from": "crash", "to": "detect"},
            {"from": "detect", "to": "freeze"},
            {"from": "freeze", "to": "sweep"},
            {"from": "sweep", "to": "restart"},
            {"from": "restart", "to": "ready"},
        ],
        width=1260,
        height=500,
    )
    mapping = [
        ("f1_system_architecture.svg", f1),
        ("f2_write_path_sequence.svg", f2),
        ("f3_recovery_flow.svg", f3),
    ]
    written: List[str] = []
    for filename, svg_text in mapping:
        write_paper_figure(
            output_dir,
            f"figures/{filename}",
            svg_text,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )
    return written


def generate_f6_f13_sources(output_dir: pathlib.Path, *, write_auxiliary_figures: bool = True) -> List[str]:
    if not write_auxiliary_figures:
        return []
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    mapping = [
        (
            "f6_research_problem_scope.svg",
            svg_flow_figure(
                "研究问题落点图",
                [
                    {"id": "backend", "label": "对象存储后端\n低成本 / 可扩展", "x": 70, "y": 100, "w": 210, "h": 78, "fill": "#ede9fe"},
                    {"id": "legacy", "label": "遗留文件型应用\nCFITSIO / POSIX", "x": 70, "y": 220, "w": 210, "h": 78, "fill": "#eff6ff"},
                    {"id": "workload", "label": "阶段同步型负载\n改写 / 确认 / 校验", "x": 70, "y": 340, "w": 210, "h": 78, "fill": "#fef3c7"},
                    {"id": "question", "label": "研究问题\n对象后端如何承接\n阶段同步型文件负载", "x": 430, "y": 210, "w": 260, "h": 100, "fill": "#fff7ed", "weight": "600"},
                    {"id": "goal", "label": "目标\n最小语义契约下\n可运行 / 可确认 / 可恢复", "x": 840, "y": 210, "w": 260, "h": 100, "fill": "#ecfdf5", "weight": "600"},
                ],
                [
                    {"from": "backend", "to": "question"},
                    {"from": "legacy", "to": "question"},
                    {"from": "workload", "to": "question"},
                    {"from": "question", "to": "goal"},
                ],
                height=520,
            ),
        ),
        (
            "f7_three_layer_tension.svg",
            svg_flow_figure(
                "三层矛盾统一图",
                [
                    {"id": "interface", "label": "接口层矛盾\n应用期待文件接口\n对象后端提供 object API", "x": 70, "y": 100, "w": 285, "h": 92, "fill": "#eff6ff"},
                    {"id": "semantics", "label": "语义层矛盾\n应用期待局部改写与确认\n对象后端偏向整对象发布", "x": 447, "y": 100, "w": 285, "h": 92, "fill": "#fef3c7"},
                    {"id": "recovery", "label": "恢复层矛盾\n应用期待回到最近确认版本\n对象后端存在上传中间态", "x": 824, "y": 100, "w": 285, "h": 92, "fill": "#fee2e2"},
                    {"id": "contract", "label": "最小语义契约", "x": 455, "y": 275, "w": 270, "h": 72, "fill": "#fff7ed", "weight": "600"},
                    {"id": "accept", "label": "前端接纳语义", "x": 145, "y": 430, "w": 220, "h": 64, "fill": "#ecfdf5"},
                    {"id": "barrier", "label": "阶段确认语义", "x": 480, "y": 430, "w": 220, "h": 64, "fill": "#dbeafe"},
                    {"id": "safe", "label": "已确认版本安全", "x": 815, "y": 430, "w": 220, "h": 64, "fill": "#ede9fe"},
                ],
                [
                    {"from": "interface", "to": "contract"},
                    {"from": "semantics", "to": "contract"},
                    {"from": "recovery", "to": "contract"},
                    {"from": "contract", "to": "accept"},
                    {"from": "contract", "to": "barrier"},
                    {"from": "contract", "to": "safe"},
                ],
                height=560,
            ),
        ),
        (
            "f8_stage_synchronous_timeline.svg",
            svg_sequence_figure(
                "阶段同步型工作负载时间线图",
                [("app", "应用"), ("gateway", "文件接口网关"), ("worker", "后台写回"), ("store", "对象存储")],
                [
                    {"from": "app", "to": "gateway", "label": "持续读写与定位"},
                    {"from": "gateway", "to": "app", "label": "前台接纳成立", "dashed": True, "color": "#0f766e"},
                    {"from": "gateway", "to": "worker", "label": "持续提交后台写入事件"},
                    {"from": "worker", "to": "store", "label": "异步上传与发布"},
                    {"from": "app", "to": "gateway", "label": "阶段同步或关闭"},
                    {"from": "gateway", "to": "worker", "label": "请求当前阶段收敛"},
                    {"from": "worker", "to": "store", "label": "收敛未完成上传"},
                    {"from": "worker", "to": "gateway", "label": "确认边界推进", "dashed": True, "color": "#0f766e"},
                    {"from": "gateway", "to": "app", "label": "阶段确认返回", "dashed": True, "color": "#0f766e"},
                    {"from": "app", "to": "gateway", "label": "下一阶段继续读写"},
                    {"from": "app", "to": "app", "label": "文件级校验 / 下游消费"},
                ],
                sections=[
                    {"label": "阶段 N：持续修改", "start": 0, "end": 3, "fill": "#f8fafc"},
                    {"label": "阶段边界：确认锚点", "start": 4, "end": 8, "fill": "#fff7ed"},
                    {"label": "阶段后：结果可校验", "start": 9, "end": 10, "fill": "#ecfdf5"},
                ],
            ),
        ),
        (
            "f9_minimal_contract_layers.svg",
            svg_flow_figure(
                "最小语义契约层级图",
                [
                    {"id": "accept", "label": "前端接纳语义\nwrite 返回前数据已进入受管状态", "x": 360, "y": 92, "w": 460, "h": 82, "fill": "#ecfdf5"},
                    {"id": "barrier", "label": "阶段确认语义\n把阶段边界变成可判定确认点", "x": 360, "y": 232, "w": 460, "h": 96, "fill": "#dbeafe"},
                    {"id": "safe", "label": "已确认版本安全\n故障或恢复之后回到最近已确认版本", "x": 360, "y": 390, "w": 460, "h": 82, "fill": "#ede9fe"},
                ],
                [{"from": "accept", "to": "barrier"}, {"from": "barrier", "to": "safe"}],
                height=540,
            ),
        ),
        (
            "f10_state_transition.svg",
            svg_flow_figure(
                "状态转移图",
                [
                    {"id": "start", "label": "开始", "x": 54, "y": 218, "w": 88, "h": 52, "rx": 26, "fill": "#f8fafc"},
                    {"id": "managed", "label": "前端受管\nwrite 被接纳", "x": 205, "y": 200, "w": 150, "h": 88, "fill": "#ecfdf5"},
                    {"id": "pending", "label": "待写回\n事件进入后台", "x": 430, "y": 200, "w": 150, "h": 88, "fill": "#fef3c7"},
                    {"id": "uploaded", "label": "已写回\n对象上传准备完成", "x": 655, "y": 200, "w": 160, "h": 88, "fill": "#dbeafe"},
                    {"id": "confirmed", "label": "已确认\n确认边界推进", "x": 900, "y": 200, "w": 150, "h": 88, "fill": "#ede9fe"},
                    {"id": "end", "label": "释放", "x": 260, "y": 390, "w": 88, "h": 52, "rx": 26, "fill": "#fee2e2"},
                ],
                [
                    {"from": "start", "to": "managed"},
                    {"from": "managed", "to": "pending", "label": "写入事件"},
                    {"from": "pending", "to": "uploaded", "label": "上传 / 发布准备"},
                    {"from": "uploaded", "to": "confirmed", "label": "确认完成"},
                    {"points": [(975, 200), (975, 120), (280, 120), (280, 200)], "label": "下一阶段继续改写", "color": "#0f766e"},
                    {"from": "managed", "to": "end", "label": "文件释放或删除", "dashed": True},
                ],
                height=520,
            ),
        ),
        (
            "f11_confirmation_boundary.svg",
            svg_sequence_figure(
                "确认边界推进图",
                [("app", "应用"), ("gateway", "文件接口网关"), ("meta", "文件状态"), ("ring", "事件队列"), ("worker", "后台写回")],
                [
                    {"from": "app", "to": "gateway", "label": "请求阶段同步"},
                    {"from": "gateway", "to": "meta", "label": "记录新的确认请求"},
                    {"from": "gateway", "to": "ring", "label": "提交同步事件"},
                    {"from": "worker", "to": "ring", "label": "取出同步事件"},
                    {"from": "worker", "to": "worker", "label": "完成当前阶段收敛"},
                    {"from": "worker", "to": "meta", "label": "推进确认边界"},
                    {"from": "worker", "to": "meta", "label": "记录成功结果"},
                    {"from": "gateway", "to": "meta", "label": "等待确认边界"},
                    {"from": "meta", "to": "gateway", "label": "确认已经覆盖请求", "dashed": True, "color": "#0f766e"},
                    {"from": "gateway", "to": "app", "label": "同步返回成功", "dashed": True, "color": "#0f766e"},
                ],
            ),
        ),
        (
            "f12_module_observability_map.svg",
            svg_flow_figure(
                "模块—数据结构—可观测量映射图",
                [
                    {"id": "shim", "label": "shim", "x": 95, "y": 130, "w": 150, "h": 52, "fill": "#eff6ff"},
                    {"id": "worker", "label": "worker", "x": 95, "y": 225, "w": 150, "h": 52, "fill": "#fef3c7"},
                    {"id": "recover", "label": "recover", "x": 95, "y": 320, "w": 150, "h": 52, "fill": "#fee2e2"},
                    {"id": "fm", "label": "FileMeta\nsync / ack / epoch", "x": 420, "y": 95, "w": 210, "h": 70},
                    {"id": "sb", "label": "SuperBlock\npage pool / gate / owner", "x": 420, "y": 190, "w": 210, "h": 70},
                    {"id": "mvh", "label": "ManifestVisibleHead\ngeneration / extents", "x": 420, "y": 285, "w": 210, "h": 70},
                    {"id": "bl", "label": "BackendBudgetLedger\nvisible / retired / orphan", "x": 420, "y": 380, "w": 210, "h": 70},
                    {"id": "obs1", "label": "确认观测\nsync gap / errno\nwrite-commit lag", "x": 850, "y": 130, "w": 220, "h": 78, "fill": "#ecfdf5"},
                    {"id": "obs2", "label": "压力观测\ndirty pages / queue depth\nbackpressure state", "x": 850, "y": 250, "w": 220, "h": 78, "fill": "#dbeafe"},
                    {"id": "obs3", "label": "恢复观测\nsession_id\nREADY / SYNCING", "x": 850, "y": 370, "w": 220, "h": 78, "fill": "#ede9fe"},
                ],
                [
                    {"from": "shim", "to": "fm"},
                    {"from": "shim", "to": "sb"},
                    {"from": "worker", "to": "mvh"},
                    {"from": "worker", "to": "bl"},
                    {"from": "worker", "to": "sb"},
                    {"from": "recover", "to": "sb"},
                    {"from": "recover", "to": "fm"},
                    {"from": "fm", "to": "obs1"},
                    {"from": "mvh", "to": "obs1"},
                    {"from": "sb", "to": "obs2"},
                    {"from": "bl", "to": "obs2"},
                    {"from": "sb", "to": "obs3"},
                    {"from": "fm", "to": "obs3"},
                ],
                height=560,
                groups=[
                    {"label": "运行模块", "x": 55, "y": 80, "w": 230, "h": 330, "fill": "#f8fafc"},
                    {"label": "核心数据结构", "x": 380, "y": 70, "w": 290, "h": 410, "fill": "#fff7ed"},
                    {"label": "可观测量", "x": 810, "y": 85, "w": 300, "h": 395, "fill": "#f8fafc"},
                ],
            ),
        ),
        (
            "f13_observation_pipeline.svg",
            svg_flow_figure(
                "实验观测框架图",
                [
                    {"id": "workload", "label": "workload\nbenchmark / longtest", "x": 55, "y": 220, "w": 185, "h": 74, "fill": "#eff6ff"},
                    {"id": "runtime", "label": "运行时产物\npool / mechanism\ntail latency / snapshots", "x": 315, "y": 205, "w": 220, "h": 104, "fill": "#fef3c7"},
                    {"id": "parser", "label": "解析与汇总\nbuild_paper_supplement_bundle.py", "x": 625, "y": 215, "w": 245, "h": 84, "fill": "#fff7ed"},
                    {"id": "tables", "label": "表\n平台 / 结果 / 证据映射", "x": 955, "y": 105, "w": 170, "h": 70, "fill": "#ecfdf5"},
                    {"id": "figures", "label": "图\n结构 / 性能 / 运行", "x": 955, "y": 220, "w": 170, "h": 70, "fill": "#dbeafe"},
                    {"id": "indexes", "label": "索引\nbundle / data / raw", "x": 955, "y": 335, "w": 170, "h": 70, "fill": "#ede9fe"},
                    {"id": "review", "label": "review 审计文档\n产物字典 / runtime audit", "x": 610, "y": 370, "w": 265, "h": 72, "fill": "#f8fafc"},
                ],
                [
                    {"from": "workload", "to": "runtime"},
                    {"from": "runtime", "to": "parser"},
                    {"from": "parser", "to": "tables"},
                    {"from": "parser", "to": "figures"},
                    {"from": "parser", "to": "indexes"},
                    {"from": "runtime", "to": "review", "dashed": True},
                ],
                height=520,
            ),
        ),
    ]
    written: List[str] = []
    for filename, svg_text in mapping:
        write_paper_figure(
            output_dir,
            f"figures/{filename}",
            svg_text,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )
    return written


def append_elapsed_marker(lines: List[str], series_name: str, x: float, y: float, *, legend: bool = False) -> None:
    if series_name == "native_posix":
        lines.append(
            f'<circle data-marker="{series_name}" cx="{x:.1f}" cy="{y:.1f}" r="5.8" '
            f'fill="#111111" stroke="#111111" stroke-width="2"/>'
        )
    elif series_name == "shm_only":
        size = 11.6
        lines.append(
            f'<rect data-marker="{series_name}" x="{x - size / 2.0:.1f}" y="{y - size / 2.0:.1f}" '
            f'width="{size:.1f}" height="{size:.1f}" fill="#ffffff" stroke="#111111" stroke-width="2"/>'
        )
    elif series_name == "tachyon":
        size = 7.0
        points = (
            f"{x:.1f},{y - size:.1f} "
            f"{x - size:.1f},{y + size:.1f} "
            f"{x + size:.1f},{y + size:.1f}"
        )
        lines.append(
            f'<polygon data-marker="{series_name}" points="{points}" fill="#111111" stroke="#111111" stroke-width="2"/>'
        )
    else:
        lines.append(
            f'<circle data-marker="{series_name}" cx="{x:.1f}" cy="{y:.1f}" r="5.8" '
            f'fill="#ffffff" stroke="#111111" stroke-width="2"/>'
        )


def svg_elapsed_dot_chart_for_test(
    group_labels: Sequence[str],
    series_order: Sequence[str],
    values_by_group: Dict[str, Dict[str, float]],
    *,
    legend_items: Optional[Sequence[Tuple[str, str]]] = None,
) -> str:
    def group_positive_values(group_label: str) -> List[float]:
        group_values = values_by_group.get(group_label, {})
        return [
            float(group_values.get(series_name, 0.0))
            for series_name in series_order
            if float(group_values.get(series_name, 0.0)) > 0.0
        ]

    non_cfitsio_labels = [label for label in group_labels if "cfitsio" not in label.lower()]
    shared_non_cfitsio_values = [
        value
        for label in non_cfitsio_labels
        for value in group_positive_values(label)
    ]
    shared_non_cfitsio_axis_max = max(shared_non_cfitsio_values) if shared_non_cfitsio_values else 1.0
    if shared_non_cfitsio_axis_max <= 0.0:
        shared_non_cfitsio_axis_max = 1.0

    width = 1120
    row_h = 76
    height = 172 + len(group_labels) * row_h
    margin_l = 226
    margin_r = 260
    margin_t = 134
    plot_w = width - margin_l - margin_r
    legend_y = FIGURE_SUBTITLE_Y_COMPACT + 30.0
    value_font_size = 12.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(
        lines,
        width,
        "端到端能力代价",
        subtitle="对象网关可能增加总耗时；前四项共享横轴，CFITSIO 轨迹重放单独缩放",
    )
    rendered_legend_items = legend_items or [(display_backend_label(name), "#111111") for name in series_order]
    legend_start_x = margin_l
    for idx, series_name in enumerate(series_order):
        label = rendered_legend_items[idx][0] if idx < len(rendered_legend_items) else display_backend_label(series_name)
        x = legend_start_x + idx * 170.0
        append_elapsed_marker(lines, series_name, x, legend_y, legend=True)
        lines.append(f'<text x="{x + 14.0:.1f}" y="{legend_y + 4.0:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">{svg_escape(label)}</text>')
    for group_index, group_label in enumerate(group_labels):
        y0 = margin_t + group_index * row_h
        center_y = y0 + 26.0
        group_values = values_by_group.get(group_label, {})
        available_values = group_positive_values(group_label)
        group_max = max(available_values) if available_values else 1.0
        axis_max = group_max if "cfitsio" in group_label.lower() else shared_non_cfitsio_axis_max
        if axis_max <= 0.0:
            axis_max = 1.0
        display_label = display_workload_label(group_label)
        lines.append(f'<text x="{margin_l - 24.0:.1f}" y="{center_y + 5.0:.1f}" text-anchor="end" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(display_label)}</text>')
        lines.append(f'<line x1="{margin_l:.1f}" y1="{center_y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{center_y:.1f}" stroke="#111111" stroke-width="2"/>')
        axis_label_y = center_y + 24.0
        lines.append(f'<text x="{margin_l:.1f}" y="{axis_label_y:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">0</text>')
        lines.append(
            f'<text data-axis-max="{svg_escape(display_label)}" x="{margin_l + plot_w + 12.0:.1f}" y="{center_y - 8.0:.1f}" '
            f'text-anchor="start" font-size="11" font-family="{BODY_FONT_FAMILY}">上限 {format_svg_number(axis_max)} s</text>'
        )
        for series_index, series_name in enumerate(series_order):
            value = float(group_values.get(series_name, 0.0))
            ratio = 0.0 if axis_max <= 0.0 else max(0.0, min(1.0, value / axis_max))
            x = margin_l + ratio * plot_w
            y = center_y - 18.0 + series_index * 18.0
            lines.append(f'<line x1="{x:.1f}" y1="{center_y:.1f}" x2="{x:.1f}" y2="{y:.1f}" stroke="#111111" stroke-width="2"/>')
            append_elapsed_marker(lines, series_name, x, y)
            if x > margin_l + plot_w - 110.0:
                label_x = x - 18.0
                label_y = y + 4.0
                anchor = "end"
            else:
                label_x = x + 12.0
                label_y = y + 4.0
                anchor = "start"
            lines.append(f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="{anchor}" font-size="{value_font_size:.0f}" font-family="{BODY_FONT_FAMILY}">{format_svg_number(value)} s</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def generate_f4_figures(output_dir: pathlib.Path,
                        thesis_dir: pathlib.Path,
                        realworld_dir: pathlib.Path,
                        *,
                        write_auxiliary_figures: bool = True) -> List[str]:
    thesis_data = load_json(thesis_dir / "aggregate_summary.json")
    realworld_data = load_json(realworld_dir / "aggregate_summary.json")

    backend_order = ("native_posix", "shm_only", "tachyon")
    backend_legend_items = [(display_backend_label(name), BACKEND_COLOR_MAP[name]) for name in backend_order]

    def add_bar_legend(lines: List[str], width: int, items: Sequence[Tuple[str, str]]) -> None:
        start_x = width / 2.0 - ((len(items) - 1) * 165.0) / 2.0
        legend_y = FIGURE_SUBTITLE_Y_COMPACT + 14.0
        for idx, (label, color) in enumerate(items):
            x = start_x + idx * 165.0
            lines.append(f'<rect x="{x:.1f}" y="{legend_y - 10:.1f}" width="18" height="18" rx="3" fill="{color}" stroke="#6b5b4d" stroke-width="0.5"/>')
            lines.append(
                f'<text x="{x + 26:.1f}" y="{legend_y + 4:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">{svg_escape(label)}</text>'
            )

    def svg_bar_chart(title: str,
                      x_labels: Sequence[str],
                      values: Sequence[float],
                      y_label: str,
                      colors: Sequence[str],
                      *,
                      legend_items: Sequence[Tuple[str, str]] = ()) -> str:
        clean_title = strip_figure_prefix(title)
        width = 960
        height = 492
        margin_l = 104
        margin_r = 56
        margin_t = 104 if legend_items else 88
        margin_b = 152
        axis_label_x = 34.0
        plot_w = width - margin_l - margin_r
        plot_h = height - margin_t - margin_b
        vmax = max(values) if values else 1.0
        if vmax <= 0:
            vmax = 1.0
        lines = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            '<rect width="100%" height="100%" fill="#fffdf8"/>',
            f'<text x="{axis_label_x:.1f}" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 {axis_label_x:.1f} {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{display_axis_label(y_label)}</text>',
        ]
        append_svg_title_block(lines, width, clean_title)
        if legend_items:
            add_bar_legend(lines, width, legend_items)
        for tick in range(6):
            yv = vmax * tick / 5.0
            y = margin_t + plot_h - plot_h * tick / 5.0
            lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
            lines.append(
                f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{format_svg_number(yv)}</text>'
            )
        n = len(values)
        bar_w = max(18.0, plot_w / max(1, n) * 0.65)
        step = plot_w / max(1, n)
        for i, (label, value, color) in enumerate(zip(x_labels, values, colors)):
            cx = margin_l + step * (i + 0.5)
            bh = 0 if vmax == 0 else (value / vmax) * plot_h
            x = cx - bar_w / 2
            y = margin_t + plot_h - bh
            lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{color}" stroke="#6b5b4d" stroke-width="0.5"/>')
            value_y = max(y - 8.0, margin_t - 10.0)
            lines.append(
                f'<text x="{cx:.1f}" y="{value_y:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{format_svg_number(value)}</text>'
            )
            label_y = margin_t + plot_h + 26.0
            lines.append(f'<text x="{cx:.1f}" y="{label_y:.1f}" transform="rotate(35 {cx:.1f} {label_y:.1f})" text-anchor="start" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(label)}</text>')
        lines.append("</svg>")
        return "\n".join(lines) + "\n"

    def svg_grouped_bar_chart(title: str,
                              group_labels: Sequence[str],
                              series_order: Sequence[str],
                              values_by_group: Dict[str, Dict[str, float]],
                              y_label: str,
                              *,
                              legend_items: Sequence[Tuple[str, str]]) -> str:
        clean_title = strip_figure_prefix(title)
        width = 960
        height = 488
        margin_l = 104
        margin_r = 56
        margin_t = 104
        margin_b = 140
        axis_label_x = 34.0
        plot_w = width - margin_l - margin_r
        plot_h = height - margin_t - margin_b
        values = [
            float(values_by_group.get(group_label, {}).get(series_name, 0.0))
            for group_label in group_labels
            for series_name in series_order
        ]
        vmax = max(values) if values else 1.0
        if vmax <= 0:
            vmax = 1.0
        group_count = max(1, len(group_labels))
        group_w = plot_w / group_count
        inner_gap = 8.0
        bar_w = min(34.0, max(18.0, (group_w - 28.0 - inner_gap * (len(series_order) - 1)) / max(1, len(series_order))))
        total_bar_w = len(series_order) * bar_w + (len(series_order) - 1) * inner_gap
        value_font_size = 11.0
        small_value_threshold = max(vmax * 0.035, 0.05)
        lines = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            '<rect width="100%" height="100%" fill="#fffdf8"/>',
            f'<text x="{axis_label_x:.1f}" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 {axis_label_x:.1f} {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{display_axis_label(y_label)}</text>',
        ]
        append_svg_title_block(lines, width, clean_title)
        add_bar_legend(lines, width, legend_items)
        for tick in range(6):
            yv = vmax * tick / 5.0
            y = margin_t + plot_h - plot_h * tick / 5.0
            lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
            lines.append(
                f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{format_svg_number(yv)}</text>'
            )
        for group_index, group_label in enumerate(group_labels):
            group_x0 = margin_l + group_index * group_w
            group_center = group_x0 + group_w / 2.0
            bar_x0 = group_center - total_bar_w / 2.0
            group_values = values_by_group.get(group_label, {})
            for series_index, series_name in enumerate(series_order):
                value = float(group_values.get(series_name, 0.0))
                bh = 0 if vmax == 0 else (value / vmax) * plot_h
                x = bar_x0 + series_index * (bar_w + inner_gap)
                y = margin_t + plot_h - bh
                color = BACKEND_COLOR_MAP.get(series_name, "#999999")
                lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{color}" stroke="#6b5b4d" stroke-width="0.5"/>')
                value_label = format_svg_number(value)
                if value <= small_value_threshold:
                    value_y = margin_t + plot_h - 6.0 - series_index * 14.0
                else:
                    value_y = y - 6.0
                lines.append(
                    f'<text x="{x + bar_w/2:.1f}" y="{value_y:.1f}" text-anchor="middle" font-size="{value_font_size:.0f}" font-family="{BODY_FONT_FAMILY}">{value_label}</text>'
                )
            lines.append(
                f'<text x="{group_center:.1f}" y="{margin_t + plot_h + 30:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(group_label)}</text>'
            )
        lines.append("</svg>")
        return "\n".join(lines) + "\n"

    def svg_elapsed_dot_chart(group_labels: Sequence[str],
                              series_order: Sequence[str],
                              values_by_group: Dict[str, Dict[str, float]],
                              *,
                              legend_items: Sequence[Tuple[str, str]]) -> str:
        return svg_elapsed_dot_chart_for_test(
            group_labels,
            series_order,
            values_by_group,
            legend_items=legend_items,
        )

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    written: List[str] = []

    thesis_group_labels: List[str] = []
    thesis_values_by_group: Dict[str, Dict[str, float]] = {}
    for group in thesis_data["groups"]:
        workload = str(group["workload"])
        backend = str(group["backend"])
        if workload not in thesis_values_by_group:
            thesis_group_labels.append(workload)
            thesis_values_by_group[workload] = {}
        thesis_values_by_group[workload][backend] = float(group["metrics"]["elapsed_seconds"]["mean"])
    thesis_svg = svg_elapsed_dot_chart(
        thesis_group_labels,
        backend_order,
        thesis_values_by_group,
        legend_items=backend_legend_items,
    )
    write_paper_figure(
        output_dir,
        "figures/f4_thesis_elapsed.svg",
        thesis_svg,
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )

    rw_labels: List[str] = []
    rw_tp: List[float] = []
    rw_colors: List[str] = []
    for group in realworld_data["groups"]:
        if "throughput_mib_per_s" not in group["metrics"]:
            continue
        rw_labels.append(display_backend_label(group["backend"]))
        rw_tp.append(float(group["metrics"]["throughput_mib_per_s"]["mean"]))
        rw_colors.append(BACKEND_COLOR_MAP.get(group["backend"], "#999999"))
    if write_auxiliary_figures:
        rw_svg = svg_bar_chart("Real-World 吞吐", rw_labels, rw_tp, "MiB/s", rw_colors)
        write_paper_figure(
            output_dir,
            "figures/f4_realworld_throughput.svg",
            rw_svg,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )

    sync_labels: List[str] = []
    sync_values: List[float] = []
    sync_colors: List[str] = []
    for group in realworld_data["groups"]:
        if "sync_wait_seconds" not in group["metrics"]:
            continue
        sync_labels.append(display_backend_label(group["backend"]))
        sync_values.append(float(group["metrics"]["sync_wait_seconds"]["mean"]) * 1000.0)
        sync_colors.append(BACKEND_COLOR_MAP.get(group["backend"], "#999999"))
    if write_auxiliary_figures:
        sync_svg = svg_bar_chart("Real-World 同步等待", sync_labels, sync_values, "ms", sync_colors)
        write_paper_figure(
            output_dir,
            "figures/f4_realworld_sync_wait.svg",
            sync_svg,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )
    return written


def generate_f4_write_p95_from_current_data(output_dir: pathlib.Path, *, write_auxiliary_figures: bool = True) -> List[str]:
    data_path = output_dir / "data/F4_realworld_write_p95.csv"
    if not data_path.is_file():
        return []
    from render_f4_realworld_write_p95 import load_current_values_from_csv, render_current_svg

    written: List[str] = []
    if not write_auxiliary_figures:
        return written
    write_paper_figure(
        output_dir,
        "figures/f4_realworld_write_p95.svg",
        render_current_svg(load_current_values_from_csv(data_path)),
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def svg_line_chart(title: str,
                   series: Dict[str, List[Tuple[float, float]]],
                   y_label: str,
                   x_label: str,
                   colors: Optional[Dict[str, str]] = None) -> str:
    clean_title = strip_figure_prefix(title)
    width = 1000
    height = 628
    margin_l = 112
    margin_r = 72
    margin_t = 96
    margin_b = 174
    axis_label_x = 36.0
    visible_series = [(name, points) for name, points in sorted(series.items()) if points]
    show_legend = len(visible_series) > 1
    legend_rows = math.ceil(len(visible_series) / 3) if show_legend else 0
    legend_block_h = legend_rows * 24 + 12 if show_legend else 0
    plot_top = margin_t + legend_block_h
    plot_w = width - margin_l - margin_r
    plot_h = height - plot_top - margin_b
    all_x = [x for values in series.values() for x, _ in values] or [0.0]
    all_y = [y for values in series.values() for _, y in values] or [1.0]
    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    if max_x == min_x:
        max_x += 1.0
    if max_y == min_y:
        max_y += 1.0
    palette = colors or {"auto": "#0f766e", "off": "#b45309", "lt2": "#1d4ed8"}
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{axis_label_x:.1f}" y="{plot_top + plot_h/2:.1f}" transform="rotate(-90 {axis_label_x:.1f} {plot_top + plot_h/2:.1f})" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{display_axis_label(y_label)}</text>',
        f'<text x="{margin_l + plot_w/2:.1f}" y="{height - 24}" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{display_axis_label(x_label)}</text>',
    ]
    append_svg_title_block(lines, width, clean_title)
    for tick in range(6):
        yv = min_y + (max_y - min_y) * tick / 5.0
        y = plot_top + plot_h - plot_h * tick / 5.0
        lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
        lines.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{yv:.1f}</text>')
    for tick in range(5):
        xv = min_x + (max_x - min_x) * tick / 4.0
        x = margin_l + plot_w * tick / 4.0
        lines.append(f'<line x1="{x:.1f}" y1="{plot_top}" x2="{x:.1f}" y2="{plot_top + plot_h}" stroke="#f0ebe2" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{plot_top + plot_h + 34:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{xv:.0f}</text>')
    legend_y = margin_t + 10
    legend_x = margin_l + 8
    for idx, (name, points) in enumerate(visible_series):
        color = palette.get(name, "#666666")
        path_cmd = []
        for px, py in points:
            x = margin_l + ((px - min_x) / (max_x - min_x)) * plot_w
            y = plot_top + plot_h - ((py - min_y) / (max_y - min_y)) * plot_h
            path_cmd.append(f"{'M' if not path_cmd else 'L'} {x:.1f} {y:.1f}")
            lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{color}"/>')
        lines.append(f'<path d="{" ".join(path_cmd)}" fill="none" stroke="{color}" stroke-width="2"/>')
        if show_legend:
            legend_col = idx % 3
            legend_row = idx // 3
            lx = legend_x + legend_col * 178
            ly = legend_y + legend_row * 24
            lines.append(f'<line x1="{lx}" y1="{ly}" x2="{lx + 20}" y2="{ly}" stroke="{color}" stroke-width="2"/>')
            lines.append(f'<text x="{lx + 26}" y="{ly + 4}" font-size="12" font-family="{BODY_FONT_FAMILY}">{name}</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_escape(text: Any) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def build_runtime_color_palette() -> Dict[str, str]:
    return {
        "completed_ops": "#0f766e",
        "rows_completed[source]": "#0f766e",
        "rows_completed[transform]": "#1d4ed8",
        "write_p99_us": "#b45309",
        "read_p99_us": "#7c3aed",
        "fsync_p99_us": "#dc2626",
        "row_duration_us": "#b45309",
        "free_pages": "#0f766e",
        "dirty_pages": "#dc2626",
        "pinned_pages": "#7c3aed",
        "sync_gap": "#1d4ed8",
        "commit_lag": "#9333ea",
        "mpu_queue_pending": "#b45309",
        "mpu_queue_inflight": "#ea580c",
        "event_read_miss_total": "#475569",
        "sync_request_seq": "#0f766e",
        "sync_ack_seq": "#1d4ed8",
        "max_write_epoch": "#0f766e",
        "max_committed_epoch": "#1d4ed8",
        "recover_duration_sec": "#0f766e",
        "verify_duration_sec": "#b45309",
        "restart_ready_duration_sec": "#1d4ed8",
        "total_duration_sec": "#7c3aed",
    }


def normalize_series_points(series: Dict[str, List[Tuple[float, float]]]) -> Dict[str, List[Tuple[float, float]]]:
    normalized: Dict[str, List[Tuple[float, float]]] = {}
    for name, points in series.items():
        cleaned = sorted((float(x), float(y)) for x, y in points)
        if cleaned:
            normalized[name] = cleaned
    return normalized


def svg_panel_line_figure(
    title: str,
    panels: Sequence[Tuple[str, Dict[str, List[Tuple[float, float]]]]],
    *,
    x_label: str = "时间 (s)",
    markers: Optional[Sequence[Tuple[float, str, str]]] = None,
    colors: Optional[Dict[str, str]] = None,
    x_domain: Optional[Tuple[float, float]] = None,
) -> str:
    cleaned_panels = [(label, normalize_series_points(series)) for label, series in panels if normalize_series_points(series)]
    if not cleaned_panels:
        return ""
    width = 1080
    panel_height = 188
    panel_gap = 64
    margin_l = 78
    margin_r = 40
    margin_t = 98
    margin_b = 58
    plot_w = width - margin_l - margin_r
    plot_h = panel_height
    height = margin_t + len(cleaned_panels) * (panel_height + panel_gap) - panel_gap + margin_b
    palette = build_runtime_color_palette()
    if colors:
        palette.update(colors)
    all_x = [x for _, series in cleaned_panels for points in series.values() for x, _ in points]
    if markers:
        all_x.extend(marker_x for marker_x, _, _ in markers)
    if x_domain is not None:
        all_x.extend([x_domain[0], x_domain[1]])
    if not all_x:
        all_x = [0.0, 1.0]
    min_x = min(all_x)
    max_x = max(all_x)
    if max_x <= min_x:
        max_x = min_x + 1.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(lines, width, title)
    for panel_idx, (panel_label, panel_series) in enumerate(cleaned_panels):
        panel_top = margin_t + panel_idx * (panel_height + panel_gap)
        panel_bottom = panel_top + plot_h
        panel_y = [y for points in panel_series.values() for _, y in points] or [0.0, 1.0]
        min_y = min(panel_y)
        max_y = max(panel_y)
        if max_y <= min_y:
            max_y = min_y + 1.0
        lines.append(f'<text x="{margin_l}" y="{panel_top - 20}" font-size="16" font-family="{BODY_FONT_FAMILY}">{svg_escape(panel_label)}</text>')
        for tick in range(6):
            y_value = min_y + (max_y - min_y) * tick / 5.0
            y = panel_bottom - plot_h * tick / 5.0
            lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
            lines.append(
                f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{y_value:.1f}")}</text>'
            )
        for tick in range(5):
            x_value = min_x + (max_x - min_x) * tick / 4.0
            x = margin_l + plot_w * tick / 4.0
            lines.append(f'<line x1="{x:.1f}" y1="{panel_top}" x2="{x:.1f}" y2="{panel_bottom}" stroke="#f0ebe2" stroke-width="1"/>')
            lines.append(
                f'<text x="{x:.1f}" y="{panel_bottom + 18:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{x_value:.2f}")}</text>'
            )
        if markers:
            for marker_x, marker_label, marker_color in markers:
                x = margin_l + ((marker_x - min_x) / (max_x - min_x)) * plot_w
                lines.append(f'<line x1="{x:.1f}" y1="{panel_top}" x2="{x:.1f}" y2="{panel_bottom}" stroke="{marker_color}" stroke-dasharray="4 4" stroke-width="1.5"/>')
                lines.append(
                    f'<text x="{x + 4:.1f}" y="{panel_top + 14:.1f}" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="{marker_color}">{svg_escape(marker_label)}</text>'
                )
        legend_x = margin_l + 8
        legend_y = panel_top + 18
        for series_idx, (series_name, points) in enumerate(panel_series.items()):
            color = palette.get(series_name, "#666666")
            path_cmd: List[str] = []
            for px, py in points:
                x = margin_l + ((px - min_x) / (max_x - min_x)) * plot_w
                y = panel_bottom - ((py - min_y) / (max_y - min_y)) * plot_h
                path_cmd.append(f"{'M' if not path_cmd else 'L'} {x:.1f} {y:.1f}")
                lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.8" fill="{color}"/>')
            lines.append(f'<path d="{" ".join(path_cmd)}" fill="none" stroke="{color}" stroke-width="2"/>')
            legend_col = series_idx % 4
            legend_row = series_idx // 4
            lx = legend_x + legend_col * 165
            ly = legend_y + legend_row * 18
            lines.append(f'<line x1="{lx}" y1="{ly}" x2="{lx + 20}" y2="{ly}" stroke="{color}" stroke-width="2"/>')
            lines.append(f'<text x="{lx + 26}" y="{ly + 4}" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(series_name)}</text>')
    lines.append(
        f'<text x="{width/2:.1f}" y="{height - 14:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(x_label)}</text>'
    )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def format_runtime_axis_value(value: float) -> str:
    if abs(value) >= 100:
        return f"{value:.0f}"
    if abs(value) >= 10:
        return f"{value:.1f}"
    return f"{value:.2f}"


def svg_runtime_overview_figure(title: str, overview: Dict[str, Any]) -> str:
    panels = overview.get("panels") or []
    if not panels:
        return ""
    palette = build_runtime_color_palette()
    width = 1180
    margin_l = 92
    margin_r = 40
    stage_top = 94
    stage_h = 34
    panel_top = stage_top + stage_h + 38
    panel_h = 114
    panel_gap = 38
    margin_b = 68
    plot_w = width - margin_l - margin_r
    total_panel_h = len(panels) * panel_h + (len(panels) - 1) * panel_gap
    height = panel_top + total_panel_h + margin_b
    max_x = float(overview.get("max_x") or 1.0)
    if max_x <= 0:
        max_x = 1.0

    subtitle = "统一零点：写阶段开始；应用为事件流，页池与后台为离散采样。"
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(lines, width, title, subtitle=subtitle)

    lines.append(
        f'<rect x="{margin_l:.1f}" y="{stage_top:.1f}" width="{plot_w:.1f}" height="{stage_h:.1f}" rx="10" fill="#f5efe6" stroke="#d8d1c7"/>'
    )
    lines.append(
        f'<text x="{margin_l - 12:.1f}" y="{stage_top + stage_h/2 + 4:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#334155">阶段</text>'
    )

    boundaries: List[Tuple[float, str]] = []
    for start_x, end_x, label, color in overview.get("stage_spans") or []:
        x1 = margin_l + (start_x / max_x) * plot_w
        x2 = margin_l + (end_x / max_x) * plot_w
        lines.append(
            f'<rect x="{x1:.1f}" y="{stage_top + 4:.1f}" width="{max(2.0, x2 - x1):.1f}" height="{stage_h - 8:.1f}" rx="8" fill="{color}" stroke="#ffffff"/>'
        )
        lines.append(
            f'<text x="{(x1 + x2) / 2.0:.1f}" y="{stage_top + stage_h/2 + 4:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#0f172a">{svg_escape(label)}</text>'
        )
        boundaries.append((start_x, color))
        boundaries.append((end_x, color))

    unique_boundaries: List[Tuple[float, str]] = []
    seen_boundary: set = set()
    for x_value, color in sorted(boundaries):
        rounded = round(x_value, 6)
        if rounded in seen_boundary:
            continue
        seen_boundary.add(rounded)
        unique_boundaries.append((x_value, color))

    tick_count = 6
    for tick in range(tick_count):
        x_value = max_x * tick / (tick_count - 1)
        x = margin_l + (x_value / max_x) * plot_w
        lines.append(
            f'<line x1="{x:.1f}" y1="{stage_top + stage_h + 8:.1f}" x2="{x:.1f}" y2="{height - margin_b:.1f}" stroke="#efe7dc" stroke-width="1"/>'
        )

    for x_value, color in unique_boundaries:
        x = margin_l + (x_value / max_x) * plot_w
        lines.append(
            f'<line x1="{x:.1f}" y1="{stage_top + stage_h:.1f}" x2="{x:.1f}" y2="{height - margin_b:.1f}" stroke="{color}" stroke-dasharray="4 4" stroke-width="1.2"/>'
        )

    for panel_idx, panel in enumerate(panels):
        top = panel_top + panel_idx * (panel_h + panel_gap)
        bottom = top + panel_h
        lines.append(f'<text x="{margin_l:.1f}" y="{top - 14:.1f}" font-size="16" font-family="{BODY_FONT_FAMILY}">{svg_escape(panel["label"])}</text>')
        unit_label = str(panel.get("unit_label") or "")
        if unit_label:
            lines.append(
                f'<text x="{width - margin_r:.1f}" y="{top - 14:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#64748b">{svg_escape(unit_label)}</text>'
            )
        note = str(panel.get("annotation") or "")
        if note:
            lines.append(
                f'<text x="{margin_l + 110:.1f}" y="{top - 14:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#64748b">{svg_escape(note)}</text>'
            )

        all_y = [y for points in panel["series"].values() for _, y in points]
        if not all_y:
            continue
        min_y = min(all_y)
        max_y_panel = max(all_y)
        if panel.get("start_at_zero", False):
            min_y = 0.0
        if max_y_panel <= min_y:
            max_y_panel = min_y + 1.0
        padding = (max_y_panel - min_y) * 0.12
        if padding <= 0:
            padding = 1.0
        max_y_panel += padding
        if panel.get("start_at_zero", False):
            min_y = 0.0
        else:
            min_y = min_y - padding * 0.35

        for tick in range(5):
            ratio = tick / 4.0
            y_value = max_y_panel - (max_y_panel - min_y) * ratio
            y = top + panel_h * ratio
            lines.append(
                f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>'
            )
            lines.append(
                f'<text x="{margin_l - 8:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(format_runtime_axis_value(y_value))}</text>'
            )

        legend_x = margin_l + 8
        legend_y = top + 16
        for series_idx, (series_name, points) in enumerate(panel["series"].items()):
            color = palette.get(series_name, "#334155")
            lx = legend_x + series_idx * 170
            lines.append(f'<line x1="{lx:.1f}" y1="{legend_y:.1f}" x2="{lx + 20:.1f}" y2="{legend_y:.1f}" stroke="{color}" stroke-width="2"/>')
            lines.append(f'<text x="{lx + 26:.1f}" y="{legend_y + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(series_name)}</text>')
            normalized_points: List[Tuple[float, float, float, float]] = []
            for x_value, y_value in points:
                x = margin_l + (x_value / max_x) * plot_w
                y = bottom - ((y_value - min_y) / (max_y_panel - min_y)) * panel_h
                normalized_points.append((x_value, y_value, x, y))
            render_style = panel["render_style"]
            if render_style == "line":
                path_cmd: List[str] = []
                for _, _, x, y in normalized_points:
                    path_cmd.append(f"{'M' if not path_cmd else 'L'} {x:.1f} {y:.1f}")
                if path_cmd:
                    lines.append(f'<path d="{" ".join(path_cmd)}" fill="none" stroke="{color}" stroke-width="2"/>')
                for _, _, x, y in normalized_points:
                    lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.8" fill="{color}"/>')
            elif render_style == "interval":
                if len(normalized_points) >= 2:
                    _, y_value, x1, y = normalized_points[0]
                    _, _, x2, _ = normalized_points[-1]
                    lines.append(f'<line x1="{x1:.1f}" y1="{y:.1f}" x2="{x2:.1f}" y2="{y:.1f}" stroke="{color}" stroke-width="6" stroke-linecap="round"/>')
                    lines.append(f'<circle cx="{x1:.1f}" cy="{y:.1f}" r="4" fill="{color}"/>')
                    lines.append(f'<circle cx="{x2:.1f}" cy="{y:.1f}" r="4" fill="{color}"/>')
                    lines.append(
                        f'<text x="{(x1 + x2) / 2.0:.1f}" y="{y - 10:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="{color}">{svg_escape(format_runtime_axis_value(y_value))}</text>'
                    )
            else:
                for _, y_value, x, y in normalized_points:
                    lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.2" fill="{color}"/>')
                    lines.append(
                        f'<text x="{x:.1f}" y="{y - 8:.1f}" text-anchor="middle" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="{color}">{svg_escape(format_runtime_axis_value(y_value))}</text>'
                    )

        if panel_idx == len(panels) - 1:
            for tick in range(tick_count):
                x_value = max_x * tick / (tick_count - 1)
                x = margin_l + (x_value / max_x) * plot_w
                lines.append(
                    f'<text x="{x:.1f}" y="{bottom + 20:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(f"{x_value:.2f}")}</text>'
                )

    lines.append(
        f'<text x="{width/2:.1f}" y="{height - 16:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">相对写阶段开始的统一时间 (s)</text>'
    )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_simple_bar_chart(title: str, rows: Sequence[Tuple[str, float]], *, y_label: str) -> str:
    filtered = [(label, float(value)) for label, value in rows if value is not None]
    if not filtered:
        return ""
    width = 980
    height = 456
    margin_l = 72
    margin_r = 40
    margin_t = 92
    margin_b = 104
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    max_y = max(value for _, value in filtered)
    if max_y <= 0:
        max_y = 1.0
    bar_w = plot_w / max(len(filtered) * 1.8, 1)
    gap = bar_w * 0.8
    colors = ["#0f766e", "#1d4ed8", "#b45309", "#7c3aed", "#dc2626", "#475569"]
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="22" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 22 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(y_label)}</text>',
    ]
    append_svg_title_block(lines, width, title)
    for tick in range(6):
        y_value = max_y * tick / 5.0
        y = margin_t + plot_h - plot_h * tick / 5.0
        lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
        lines.append(
            f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{y_value:.2f}")}</text>'
        )
    for idx, (label, value) in enumerate(filtered):
        x = margin_l + gap / 2 + idx * (bar_w + gap)
        h = (value / max_y) * plot_h
        y = margin_t + plot_h - h
        color = colors[idx % len(colors)]
        lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{h:.1f}" rx="4" fill="{color}"/>')
        lines.append(
            f'<text x="{x + bar_w/2:.1f}" y="{margin_t + plot_h + 20:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(label)}</text>'
        )
        lines.append(
            f'<text x="{x + bar_w/2:.1f}" y="{y - 6:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{value:.2f}")}</text>'
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_event_timeline(
    title: str,
    events: Sequence[Dict[str, Any]],
    *,
    subtitle: str = "",
) -> str:
    filtered = [row for row in events if optional_float(row.get("ts_since_start_sec")) is not None]
    if not filtered:
        return ""
    width = 1120
    height = 344
    margin_l = 88
    margin_r = 40
    margin_t = 96
    margin_b = 124
    plot_w = width - margin_l - margin_r
    axis_y = 202
    min_x = min(optional_float(row.get("ts_since_start_sec")) or 0.0 for row in filtered)
    max_x = max(optional_float(row.get("ts_since_start_sec")) or 0.0 for row in filtered)
    if max_x <= min_x:
        max_x = min_x + 1.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(lines, width, title, subtitle=subtitle)
    lines.append(f'<line x1="{margin_l}" y1="{axis_y}" x2="{margin_l + plot_w}" y2="{axis_y}" stroke="#475569" stroke-width="2"/>')
    for tick in range(6):
        x_value = min_x + (max_x - min_x) * tick / 5.0
        x = margin_l + plot_w * tick / 5.0
        lines.append(f'<line x1="{x:.1f}" y1="{axis_y - 6}" x2="{x:.1f}" y2="{axis_y + 6}" stroke="#475569" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{axis_y + 24:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{x_value:.2f}")}</text>')
    for idx, row in enumerate(filtered):
        x_value = optional_float(row.get("ts_since_start_sec")) or 0.0
        x = margin_l + ((x_value - min_x) / (max_x - min_x)) * plot_w
        color = "#b45309" if "fault" in str(row.get("event") or "") else "#1d4ed8"
        if "recover" in str(row.get("event") or ""):
            color = "#0f766e"
        lines.append(f'<line x1="{x:.1f}" y1="{axis_y}" x2="{x:.1f}" y2="{margin_t + 24}" stroke="{color}" stroke-width="1.6"/>')
        lines.append(f'<circle cx="{x:.1f}" cy="{axis_y:.1f}" r="4.5" fill="{color}"/>')
        label_y = margin_t + 28 + (idx % 2) * 34
        lines.append(f'<text x="{x + 4:.1f}" y="{label_y:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="{color}">{svg_escape(str(row.get("event") or ""))}</text>')
        annotation = str(row.get("annotation") or "").strip()
        if annotation:
            lines.append(f'<text x="{x + 4:.1f}" y="{label_y + 14:.1f}" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(annotation)}</text>')
    lines.append(f'<text x="{width/2:.1f}" y="{height - 18:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">时间 (s)</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_scatter_chart(
    title: str,
    rows: Sequence[Dict[str, Any]],
    *,
    x_key: str,
    y_key: str,
    x_label: str,
    y_label: str,
    label_key: str = "point_label",
    color_key: str = "color",
) -> str:
    label_font_size = 10.0

    def candidate_positions(x: float, y: float, label: str) -> List[Tuple[float, float, float, str]]:
        text_w = estimate_svg_text_width(label, label_font_size)
        text_h = label_font_size * 1.15
        left = margin_l
        right = margin_l + plot_w - 12.0
        top = margin_t + 4.0
        bottom = margin_t + plot_h - 6.0

        def clamp_x(value: float) -> float:
            return max(left, min(value, right - text_w))

        def clamp_y(value: float) -> float:
            return max(top + text_h, min(value, bottom - 2.0))

        base_positions = [
            (x + 10.0, y - 9.0, 0.0, "right"),
            (x + 10.0, y + 15.0, 3.0, "right"),
            (x - text_w - 10.0, y - 9.0, 2.0, "left"),
            (x - text_w - 10.0, y + 15.0, 5.0, "left"),
            (x - text_w / 2.0, y - 13.0, 9.0, "center"),
            (x - text_w / 2.0, y + 19.0, 12.0, "center"),
        ]
        shift_values = (0.0, 12.0, -12.0, 24.0, -24.0, 36.0, -36.0, 48.0, -48.0)
        x_shift_values = (0.0, 10.0, -10.0, 20.0, -20.0, 30.0, -30.0, 40.0, -40.0)
        candidates: List[Tuple[float, float, float, str]] = []
        for base_x, base_y, base_penalty, orientation in base_positions:
            for extra_y in shift_values:
                for extra_x in x_shift_values:
                    clamped_x = clamp_x(base_x + extra_x)
                    penalty = base_penalty + abs(extra_y) * 0.6 + abs(extra_x) * 0.25
                    if orientation == "right" and clamped_x < x + 8.0:
                        penalty += 6.0
                    if orientation == "left" and clamped_x + text_w > x - 8.0:
                        penalty += 6.0
                    if orientation == "center":
                        penalty += 4.0
                    if clamped_x + text_w > right - 2.0:
                        penalty += 40.0
                    candidates.append((clamped_x, clamp_y(base_y + extra_y), penalty, orientation))
        candidates.sort(key=lambda item: item[2])
        return candidates

    def intersects(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> bool:
        return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])

    points: List[Dict[str, Any]] = []
    for row in rows:
        x_value = optional_float(row.get(x_key))
        y_value = optional_float(row.get(y_key))
        if x_value is None or y_value is None:
            continue
        points.append(
            {
                "x": x_value,
                "y": y_value,
                "label": str(row.get(label_key) or ""),
                "color": str(row.get(color_key) or "#0f766e"),
            }
        )
    if not points:
        return ""
    width = 1160
    height = 590
    margin_l = 116
    margin_r = 96
    margin_t = 96
    margin_b = 132
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    min_x = min(point["x"] for point in points)
    max_x = max(point["x"] for point in points)
    min_y = min(point["y"] for point in points)
    max_y = max(point["y"] for point in points)
    if max_x <= min_x:
        max_x = min_x + 1.0
    if max_y <= min_y:
        max_y = min_y + 1.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="36" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 36 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(y_label)}</text>',
        f'<text x="{margin_l + plot_w/2:.1f}" y="{height - 26:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(x_label)}</text>',
    ]
    append_svg_title_block(lines, width, title)
    for tick in range(6):
        x_value = min_x + (max_x - min_x) * tick / 5.0
        x = margin_l + plot_w * tick / 5.0
        lines.append(f'<line x1="{x:.1f}" y1="{margin_t}" x2="{x:.1f}" y2="{margin_t + plot_h}" stroke="#f0ebe2" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{margin_t + plot_h + 24:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{x_value:.2f}")}</text>')
    for tick in range(6):
        y_value = min_y + (max_y - min_y) * tick / 5.0
        y = margin_t + plot_h - plot_h * tick / 5.0
        lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
        lines.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{y_value:.2f}")}</text>')
    placed_label_boxes: List[Tuple[float, float, float, float]] = []
    for idx, point in enumerate(points):
        x = margin_l + ((point["x"] - min_x) / (max_x - min_x)) * plot_w
        y = margin_t + plot_h - ((point["y"] - min_y) / (max_y - min_y)) * plot_h
        color = point["color"]
        lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5.5" fill="{color}" fill-opacity="0.9"/>')
        if point["label"]:
            label = point["label"]
            text_w = estimate_svg_text_width(label, label_font_size)
            text_h = label_font_size * 1.15
            chosen_x = margin_l
            chosen_y = margin_t
            chosen_orientation = "right"
            best_box: Optional[Tuple[float, float, float, float]] = None
            best_penalty: Optional[float] = None
            for label_x, label_y, base_penalty, orientation in candidate_positions(x, y, label):
                box = (
                    label_x - 3.0,
                    label_y - text_h * 0.82 - 3.0,
                    label_x + text_w + 3.0,
                    label_y + text_h * 0.33 + 3.0,
                )
                overlap_count = sum(1 for existing in placed_label_boxes if intersects(box, existing))
                dx = abs(label_x - (x + 6.0))
                dy = abs(label_y - (y - 9.0))
                proximity_penalty = 0.0
                for existing in placed_label_boxes:
                    gap_x = max(0.0, max(existing[0] - box[2], box[0] - existing[2]))
                    gap_y = max(0.0, max(existing[1] - box[3], box[1] - existing[3]))
                    if gap_x < 12.0 and gap_y < 12.0:
                        proximity_penalty += (12.0 - gap_x) + (12.0 - gap_y)
                penalty = overlap_count * 1000.0 + proximity_penalty * 4.0 + base_penalty + dx * 0.05 + dy * 0.08
                if best_penalty is None or penalty < best_penalty:
                    best_penalty = penalty
                    chosen_x = label_x
                    chosen_y = label_y
                    chosen_orientation = orientation
                    best_box = box
                if overlap_count == 0:
                    chosen_x = label_x
                    chosen_y = label_y
                    chosen_orientation = orientation
                    best_box = box
                    break
            if best_box is not None:
                placed_label_boxes.append(best_box)
            if abs(chosen_x - x) > 14.0 or abs(chosen_y - y) > 14.0:
                if chosen_orientation == "left":
                    label_anchor_x = chosen_x + text_w
                elif chosen_orientation == "center":
                    label_anchor_x = chosen_x + text_w / 2.0
                else:
                    label_anchor_x = chosen_x
                label_anchor_y = chosen_y - text_h * 0.35
                lines.append(
                    f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{label_anchor_x:.1f}" y2="{label_anchor_y:.1f}" stroke="{color}" stroke-width="0.8" stroke-opacity="0.45"/>'
                )
            lines.append(
                f'<text x="{chosen_x:.1f}" y="{chosen_y:.1f}" font-size="{label_font_size:.0f}" font-family="{BODY_FONT_FAMILY}" fill="{color}">{svg_escape(label)}</text>'
            )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def resolve_runtime_manifest_run_dirs(run_dirs: Sequence[pathlib.Path]) -> List[pathlib.Path]:
    seen: set[pathlib.Path] = set()
    resolved: List[pathlib.Path] = []
    for run_dir in run_dirs:
        candidate = run_dir.resolve()
        manifest = candidate / RUNTIME_TELEMETRY_MANIFEST_NAME
        if not manifest.is_file():
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        resolved.append(candidate)
    return resolved


def discover_latest_child_dir_with_file(search_root: pathlib.Path, filename: str) -> Optional[pathlib.Path]:
    if not search_root.is_dir():
        return None
    candidates = sorted(search_root.glob(f"*/{filename}"), key=file_mtime, reverse=True)
    if not candidates:
        return None
    return candidates[0].parent.resolve()


def discover_child_dirs_with_file(search_root: pathlib.Path,
                                  filename: str,
                                  prefixes: Optional[Sequence[str]] = None) -> List[pathlib.Path]:
    if not search_root.is_dir():
        return []
    resolved: List[pathlib.Path] = []
    seen: set[pathlib.Path] = set()
    for candidate in sorted(search_root.glob(f"*/{filename}"), key=file_mtime, reverse=True):
        run_dir = candidate.parent.resolve()
        if prefixes and not any(run_dir.name.startswith(prefix) for prefix in prefixes):
            continue
        if run_dir in seen:
            continue
        seen.add(run_dir)
        resolved.append(run_dir)
    return resolved


def discover_benchmark_run_dirs(search_root: pathlib.Path,
                                prefixes: Sequence[str],
                                required_relative_path: str = "results.csv") -> List[pathlib.Path]:
    if not prefixes:
        return []
    return discover_child_dirs_with_file(search_root, required_relative_path, prefixes)


def latest_existing_dir(candidates: Sequence[pathlib.Path]) -> Optional[pathlib.Path]:
    existing = [candidate.resolve() for candidate in candidates if candidate.is_dir()]
    if not existing:
        return None
    return max(existing, key=file_mtime)


def has_local_t4_evidence() -> bool:
    return DEFAULT_RECOVERY_SMOKE_DIR.is_dir() and DEFAULT_KE6_DIR.is_dir()


def archived_supplement_bundle_path() -> Optional[pathlib.Path]:
    candidates = archived_supplement_bundle_candidates()
    return candidates[0] if candidates else None


def archived_supplement_bundle_candidates() -> List[pathlib.Path]:
    candidates = sorted(
        (
            *REPO_ROOT.glob("docs/review/tachyon_paper_supplement_*.tar.gz"),
            *REPO_ROOT.glob(".tachyon-validation/packages/paper_supplement_bundle*.tar.gz"),
        ),
        key=file_mtime,
        reverse=True,
    )
    return [candidate.resolve() for candidate in candidates if candidate.is_file()]


def archived_bundle_member_prefix(archive_path: pathlib.Path) -> Optional[str]:
    try:
        output = subprocess.check_output(
            ["tar", "-tzf", str(archive_path)],
            text=True,
            encoding="utf-8",
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    for line in output.splitlines():
        line = line.strip()
        if line.endswith("paper_supplement_bundle/README.md"):
            return line[:-len("/README.md")]
    return None


def extract_archived_bundle_text(archive_path: pathlib.Path, relative_path: str) -> str:
    prefix = archived_bundle_member_prefix(archive_path)
    if not prefix:
        raise FileNotFoundError(f"unable to locate paper_supplement_bundle prefix inside {archive_path}")
    member = f"{prefix}/{relative_path}"
    return subprocess.check_output(
        ["tar", "-xOf", str(archive_path), member],
        text=True,
        encoding="utf-8",
        stderr=subprocess.DEVNULL,
    )


def load_runtime_telemetry_manifest(run_dir: pathlib.Path) -> List[Dict[str, Any]]:
    manifest_path = run_dir / RUNTIME_TELEMETRY_MANIFEST_NAME
    if not manifest_path.is_file():
        return []
    payload = load_json(manifest_path)
    if not isinstance(payload, dict):
        return []
    entries = payload.get("entries") or []
    normalized: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        item["_run_dir"] = str(run_dir.resolve())
        item["_manifest_path"] = str(manifest_path.resolve())
        normalized.append(item)
    return normalized


def select_runtime_manifest_entry(run_dirs: Sequence[pathlib.Path], workload: str) -> Optional[Dict[str, Any]]:
    candidates: List[Tuple[float, int, int, Dict[str, Any]]] = []
    for run_dir in run_dirs:
        for entry in load_runtime_telemetry_manifest(run_dir):
            if str(entry.get("backend") or "") != "tachyon":
                continue
            if str(entry.get("sample_kind") or "") != "measured":
                continue
            if str(entry.get("workload") or "") != workload:
                continue
            sample_sequence = optional_int(entry.get("sample_sequence")) or 999999
            sample_index = optional_int(entry.get("sample_index")) or 999999
            candidates.append((file_mtime(run_dir), sample_sequence, sample_index, entry))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    return candidates[0][3]


def load_runtime_entry_frames(entry: Dict[str, Any]) -> Dict[str, Any]:
    run_dir = pathlib.Path(str(entry.get("_run_dir") or REPO_ROOT))
    application_path = resolve_artifact_path(entry.get("application_timeseries_csv"), base_dir=run_dir)
    pool_path = resolve_artifact_path(entry.get("pool_timeseries_csv"), base_dir=run_dir)
    mechanism_path = resolve_artifact_path(entry.get("mechanism_timeseries_csv"), base_dir=run_dir)
    return {
        "entry": entry,
        "run_dir": run_dir,
        "application_rows": safe_read_csv_rows(application_path),
        "pool_rows": safe_read_csv_rows(pool_path),
        "mechanism_rows": safe_read_csv_rows(mechanism_path),
        "application_path": application_path,
        "pool_path": pool_path,
        "mechanism_path": mechanism_path,
    }


def choose_primary_tracked_path(pool_rows: Sequence[Dict[str, str]]) -> str:
    if not pool_rows:
        return ""
    scores: Dict[str, float] = defaultdict(float)
    for row in pool_rows:
        tracked_path = str(row.get("tracked_path") or "").strip()
        if not tracked_path:
            continue
        scores[tracked_path] += 1.0
        if "/tachyon/" in tracked_path:
            scores[tracked_path] += 12.0
        if ".xform" in tracked_path:
            scores[tracked_path] += 6.0
        if row.get("sync_request_seq") not in ("", None):
            scores[tracked_path] += 8.0
        scores[tracked_path] += (optional_float(row.get("resident_pages")) or 0.0) / 16.0
        scores[tracked_path] += (
            optional_float(row.get("file_pending_remote_commit_pages")) or 0.0
        ) / 16.0
    if not scores:
        return ""
    return max(scores.items(), key=lambda item: item[1])[0]


def series_points(rows: Sequence[Dict[str, Any]], x_key: str, y_key: str, *, match: Optional[Dict[str, str]] = None) -> List[Tuple[float, float]]:
    points: List[Tuple[float, float]] = []
    for row in rows:
        if match:
            keep = True
            for key, expected in match.items():
                if str(row.get(key) or "") != expected:
                    keep = False
                    break
            if not keep:
                continue
        x_value = optional_float(row.get(x_key))
        y_value = optional_float(row.get(y_key))
        if x_value is None or y_value is None:
            continue
        points.append((x_value, y_value))
    return points


def marker_points_from_application_rows(application_rows: Sequence[Dict[str, str]]) -> List[Tuple[float, str, str]]:
    markers: List[Tuple[float, str, str]] = []
    marker_map = {
        "barrier_start": ("barrier start", "#b45309"),
        "barrier_end": ("barrier end", "#0f766e"),
        "phase_start": ("phase start", "#7c3aed"),
        "phase_end": ("phase end", "#9333ea"),
    }
    for row in application_rows:
        event_name = str(row.get("event") or "")
        if event_name not in marker_map:
            continue
        x_value = optional_float(row.get("ts_since_start_sec"))
        if x_value is None:
            continue
        label, color = marker_map[event_name]
        phase = str(row.get("phase") or row.get("stage") or "").strip()
        markers.append((x_value, f"{label} {phase}".strip(), color))
    return markers


def build_runtime_panels(entry: Dict[str, Any]) -> Dict[str, Any]:
    frames = load_runtime_entry_frames(entry)
    pool_rows = frames["pool_rows"]
    primary_path = choose_primary_tracked_path(pool_rows)
    primary_pool_rows = [row for row in pool_rows if str(row.get("tracked_path") or "").strip() == primary_path] if primary_path else list(pool_rows)
    application_rows = frames["application_rows"]
    mechanism_rows = frames["mechanism_rows"]

    application_panel: Dict[str, List[Tuple[float, float]]] = {}
    if any(row.get("completed_ops") not in ("", None) for row in application_rows):
        application_panel["completed_ops"] = series_points(application_rows, "ts_since_start_sec", "completed_ops")
    row_targets = sorted({str(row.get("target") or "").strip() for row in application_rows if str(row.get("target") or "").strip()})
    for target in row_targets:
        points = series_points(application_rows, "ts_since_start_sec", "rows_completed", match={"target": target})
        if points:
            application_panel["rows_completed[transform]" if target == "transform" else "rows_completed[source]"] = points

    latency_panel: Dict[str, List[Tuple[float, float]]] = {}
    for field_name, series_name in (
        ("write_p99_us", "write_p99_us"),
        ("read_p99_us", "read_p99_us"),
        ("fsync_p99_us", "fsync_p99_us"),
        ("duration_us", "row_duration_us"),
    ):
        points = series_points(application_rows, "ts_since_start_sec", field_name)
        if points:
            latency_panel[series_name] = points

    pool_panel: Dict[str, List[Tuple[float, float]]] = {}
    for field_name, series_name in (
        ("free_pages", "free_pages"),
        ("dirty_pages", "dirty_pages"),
        ("pinned_pages", "pinned_pages"),
    ):
        points = series_points(primary_pool_rows, "ts_since_start_sec", field_name)
        if points:
            pool_panel[series_name] = points

    control_panel: Dict[str, List[Tuple[float, float]]] = {}
    for field_name, series_name in (
        ("sync_gap", "sync_gap"),
        ("commit_lag", "commit_lag"),
        ("mpu_queue_pending", "mpu_queue_pending"),
        ("mpu_queue_inflight", "mpu_queue_inflight"),
        ("event_read_miss_total", "event_read_miss_total"),
    ):
        source_rows = primary_pool_rows if field_name in ("sync_gap", "commit_lag") else mechanism_rows
        points = series_points(source_rows, "ts_since_start_sec", field_name)
        if points:
            control_panel[series_name] = points

    return {
        "entry": entry,
        "run_dir": frames["run_dir"],
        "primary_tracked_path": primary_path,
        "application_rows": application_rows,
        "primary_pool_rows": primary_pool_rows,
        "mechanism_rows": mechanism_rows,
        "panels": [
            ("应用推进", application_panel),
            ("延迟 / 单步耗时", latency_panel),
            ("页池状态", pool_panel),
            ("同步 / 后台机制", control_panel),
        ],
        "markers": marker_points_from_application_rows(application_rows),
    }


def monotonic_elapsed_sec(row: Dict[str, Any], origin_ns: int) -> Optional[float]:
    ts_ns = optional_int(row.get("ts_monotonic_ns"))
    if ts_ns is None or ts_ns < origin_ns:
        return None
    return (ts_ns - origin_ns) / 1_000_000_000.0


def dedupe_points(points: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    cleaned = sorted((float(x), float(y)) for x, y in points)
    deduped: List[Tuple[float, float]] = []
    for point in cleaned:
        if deduped and abs(deduped[-1][0] - point[0]) < 1e-9 and abs(deduped[-1][1] - point[1]) < 1e-9:
            continue
        deduped.append(point)
    return deduped


def monotonic_series_points(rows: Sequence[Dict[str, Any]],
                            origin_ns: int,
                            y_key: str,
                            *,
                            match: Optional[Dict[str, str]] = None,
                            positive_only: bool = False) -> List[Tuple[float, float]]:
    points: List[Tuple[float, float]] = []
    for row in rows:
        if match:
            keep = True
            for key, expected in match.items():
                if str(row.get(key) or "") != expected:
                    keep = False
                    break
            if not keep:
                continue
        x_value = monotonic_elapsed_sec(row, origin_ns)
        y_value = optional_float(row.get(y_key))
        if x_value is None or y_value is None:
            continue
        if positive_only and y_value <= 0:
            continue
        points.append((x_value, y_value))
    return dedupe_points(points)


def monotonic_marker_points_from_application_rows(application_rows: Sequence[Dict[str, str]],
                                                  origin_ns: int) -> List[Tuple[float, str, str]]:
    markers: List[Tuple[float, str, str]] = []
    marker_map = {
        "barrier_start": ("barrier start", "#b45309"),
        "barrier_end": ("barrier end", "#0f766e"),
        "phase_start": ("phase start", "#7c3aed"),
        "phase_end": ("phase end", "#9333ea"),
    }
    for row in application_rows:
        event_name = str(row.get("event") or "")
        if event_name not in marker_map:
            continue
        x_value = monotonic_elapsed_sec(row, origin_ns)
        if x_value is None:
            continue
        label, color = marker_map[event_name]
        phase = str(row.get("phase") or row.get("stage") or "").strip()
        markers.append((x_value, f"{label} {phase}".strip(), color))
    return markers


def find_application_event_row(application_rows: Sequence[Dict[str, str]], event: str, phase: str) -> Optional[Dict[str, str]]:
    for row in application_rows:
        if str(row.get("event") or "") != event:
            continue
        if str(row.get("phase") or row.get("stage") or "") != phase:
            continue
        return row
    return None


def runtime_overview_origin_ns(application_rows: Sequence[Dict[str, str]],
                               pool_rows: Sequence[Dict[str, str]],
                               mechanism_rows: Sequence[Dict[str, str]]) -> Optional[int]:
    preferred = find_application_event_row(application_rows, "phase_start", "write")
    preferred_ns = optional_int(preferred.get("ts_monotonic_ns")) if preferred else None
    if preferred_ns is not None:
        return preferred_ns
    candidates = [
        optional_int(row.get("ts_monotonic_ns"))
        for rows in (application_rows, pool_rows, mechanism_rows)
        for row in rows
    ]
    filtered = [value for value in candidates if value is not None]
    return min(filtered) if filtered else None


def build_runtime_stage_spans(application_rows: Sequence[Dict[str, str]],
                              origin_ns: int) -> List[Tuple[float, float, str, str]]:
    spans: List[Tuple[float, float, str, str]] = []
    stage_specs = (
        ("phase_start", "write", "phase_end", "write", "写阶段", "#dbeafe"),
        ("barrier_start", "write", "barrier_end", "write", "同步等待", "#fef3c7"),
        ("phase_start", "read", "phase_end", "read", "读阶段", "#ede9fe"),
    )
    for start_event, start_phase, end_event, end_phase, label, color in stage_specs:
        start_row = find_application_event_row(application_rows, start_event, start_phase)
        end_row = find_application_event_row(application_rows, end_event, end_phase)
        if start_row is None or end_row is None:
            continue
        start_x = monotonic_elapsed_sec(start_row, origin_ns)
        end_x = monotonic_elapsed_sec(end_row, origin_ns)
        if start_x is None or end_x is None or end_x < start_x:
            continue
        spans.append((start_x, end_x, label, color))
    return spans


def build_runtime_overview(panel_info: Dict[str, Any]) -> Dict[str, Any]:
    application_rows = panel_info["application_rows"]
    primary_pool_rows = panel_info["primary_pool_rows"]
    mechanism_rows = panel_info["mechanism_rows"]
    origin_ns = runtime_overview_origin_ns(application_rows, primary_pool_rows, mechanism_rows)
    if origin_ns is None:
        return {}

    markers = monotonic_marker_points_from_application_rows(application_rows, origin_ns)
    stage_spans = build_runtime_stage_spans(application_rows, origin_ns)

    panels: List[Dict[str, Any]] = []

    application_series: Dict[str, List[Tuple[float, float]]] = {}
    completed_ops = monotonic_series_points(application_rows, origin_ns, "completed_ops")
    if completed_ops:
        application_series["completed_ops"] = completed_ops
        panels.append({
            "label": "应用推进",
            "unit_label": "单位：操作数",
            "series": application_series,
            "render_style": "line",
            "start_at_zero": True,
        })

    write_latency = monotonic_series_points(application_rows, origin_ns, "write_p99_us", positive_only=True)
    if write_latency:
        panels.append({
            "label": "写尾延迟",
            "unit_label": "单位：微秒",
            "series": {"write_p99_us": write_latency},
            "render_style": "line",
            "start_at_zero": True,
        })

    read_latency = monotonic_series_points(application_rows, origin_ns, "read_p99_us", positive_only=True)
    if read_latency:
        panels.append({
            "label": "读尾延迟",
            "unit_label": "单位：微秒",
            "series": {"read_p99_us": read_latency},
            "render_style": "line",
            "start_at_zero": True,
        })

    barrier_start = find_application_event_row(application_rows, "barrier_start", "write")
    barrier_end = find_application_event_row(application_rows, "barrier_end", "write")
    barrier_start_x = monotonic_elapsed_sec(barrier_start, origin_ns) if barrier_start else None
    barrier_end_x = monotonic_elapsed_sec(barrier_end, origin_ns) if barrier_end else None
    barrier_duration_us = optional_float(barrier_end.get("duration_us")) if barrier_end else None
    if barrier_duration_us is None and barrier_start_x is not None and barrier_end_x is not None:
        barrier_duration_us = (barrier_end_x - barrier_start_x) * 1_000_000.0
    if barrier_start_x is not None and barrier_end_x is not None and barrier_duration_us is not None:
        barrier_duration_ms = barrier_duration_us / 1000.0
        panels.append({
            "label": "同步等待",
            "unit_label": "单位：毫秒",
            "series": {"barrier_wait_ms": [(barrier_start_x, barrier_duration_ms), (barrier_end_x, barrier_duration_ms)]},
            "render_style": "interval",
            "start_at_zero": True,
            "annotation": f"final fsync = {barrier_duration_ms:.1f} ms",
        })

    pool_series: Dict[str, List[Tuple[float, float]]] = {}
    for field_name in ("free_pages", "dirty_pages", "pinned_pages"):
        points = monotonic_series_points(primary_pool_rows, origin_ns, field_name)
        if points:
            pool_series[field_name] = points
    if pool_series:
        panels.append({
            "label": "页池状态",
            "unit_label": "单位：页数",
            "series": pool_series,
            "render_style": "points",
            "start_at_zero": False,
            "annotation": "离散采样点，不连接成连续过程",
        })

    confirm_series: Dict[str, List[Tuple[float, float]]] = {}
    for field_name in ("sync_gap", "commit_lag"):
        points = monotonic_series_points(primary_pool_rows, origin_ns, field_name)
        if points:
            confirm_series[field_name] = points
    if confirm_series:
        panels.append({
            "label": "确认收敛",
            "unit_label": "单位：差额",
            "series": confirm_series,
            "render_style": "points",
            "start_at_zero": True,
            "annotation": "看是否回到 0，不比较不同曲线的绝对大小",
        })

    queue_series: Dict[str, List[Tuple[float, float]]] = {}
    for field_name in ("mpu_queue_pending", "mpu_queue_inflight"):
        points = monotonic_series_points(mechanism_rows, origin_ns, field_name)
        if points:
            queue_series[field_name] = points
    if queue_series:
        panels.append({
            "label": "后台队列",
            "unit_label": "单位：任务数",
            "series": queue_series,
            "render_style": "points",
            "start_at_zero": True,
            "annotation": "离散采样点，不连接成连续过程",
        })

    max_x = 0.0
    for panel in panels:
        for points in panel["series"].values():
            for x_value, _ in points:
                max_x = max(max_x, x_value)
    for start_x, end_x, _, _ in stage_spans:
        max_x = max(max_x, start_x, end_x)
    max_x = max(max_x, 0.1)

    return {
        "run_dir": panel_info["run_dir"],
        "origin_ns": origin_ns,
        "origin_label": "写阶段开始",
        "primary_tracked_path": panel_info["primary_tracked_path"],
        "markers": markers,
        "stage_spans": stage_spans,
        "panels": panels,
        "max_x": math.ceil(max_x * 10.0) / 10.0,
    }


def runtime_panel_origin_ns(panel_info: Dict[str, Any]) -> Optional[int]:
    return runtime_overview_origin_ns(
        panel_info["application_rows"],
        panel_info["primary_pool_rows"],
        panel_info["mechanism_rows"],
    )


def runtime_panel_markers(panel_info: Dict[str, Any]) -> List[Tuple[float, str, str]]:
    origin_ns = runtime_panel_origin_ns(panel_info)
    if origin_ns is None:
        return []
    return monotonic_marker_points_from_application_rows(panel_info["application_rows"], origin_ns)


def runtime_barrier_window(panel_info: Dict[str, Any], origin_ns: int) -> Optional[Tuple[float, float]]:
    start_row = find_application_event_row(panel_info["application_rows"], "barrier_start", "write")
    end_row = find_application_event_row(panel_info["application_rows"], "barrier_end", "write")
    if start_row is None or end_row is None:
        return None
    start_x = monotonic_elapsed_sec(start_row, origin_ns)
    end_x = monotonic_elapsed_sec(end_row, origin_ns)
    if start_x is None or end_x is None or end_x < start_x:
        return None
    return start_x, end_x


def write_runtime_panel_csv(path: pathlib.Path, workload: str, panel_info: Dict[str, Any]) -> None:
    rows: List[Tuple[Any, ...]] = []
    source_run = relpath(panel_info["run_dir"])
    for panel_label, panel_series in panel_info["panels"]:
        for series_name, points in panel_series.items():
            for x_value, y_value in points:
                rows.append((workload, source_run, panel_label, series_name, x_value, y_value, ""))
    for x_value, label, color in panel_info["markers"]:
        rows.append((workload, source_run, "marker", label, x_value, "", color))
    write_csv(path, ("workload", "source_run", "panel", "series", "ts_since_start_sec", "value", "annotation"), rows)


def write_runtime_overview_csv(path: pathlib.Path, workload: str, overview: Dict[str, Any]) -> None:
    rows: List[Tuple[Any, ...]] = []
    source_run = relpath(overview["run_dir"])
    for panel in overview["panels"]:
        panel_label = panel["label"]
        render_style = panel["render_style"]
        for series_name, points in panel["series"].items():
            for x_value, y_value in points:
                rows.append((workload, source_run, panel_label, series_name, render_style, x_value, y_value, panel.get("annotation", "")))
    for start_x, end_x, label, color in overview["stage_spans"]:
        rows.append((workload, source_run, "stage_band", label, "span", start_x, end_x, color))
    for x_value, label, color in overview["markers"]:
        rows.append((workload, source_run, "marker", label, "marker", x_value, "", color))
    write_csv(
        path,
        ("workload", "source_run", "panel", "series", "render_style", "ts_since_write_start_sec", "value", "annotation"),
        rows,
    )


def build_sync_sequence_rows(panel_info: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    origin_ns = runtime_panel_origin_ns(panel_info)
    if origin_ns is None:
        return []
    rows: List[Tuple[Any, ...]] = []
    for row in panel_info["primary_pool_rows"]:
        ts = monotonic_elapsed_sec(row, origin_ns)
        request_seq = optional_int(row.get("sync_request_seq"))
        ack_seq = optional_int(row.get("sync_ack_seq"))
        sync_gap = optional_int(row.get("sync_gap"))
        if ts is None or request_seq is None or ack_seq is None:
            continue
        rows.append((ts, request_seq, ack_seq, sync_gap if sync_gap is not None else "", panel_info["primary_tracked_path"]))
    return rows


def build_epoch_progress_rows(panel_info: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    origin_ns = runtime_panel_origin_ns(panel_info)
    if origin_ns is None:
        return []
    rows: List[Tuple[Any, ...]] = []
    for row in panel_info["primary_pool_rows"]:
        ts = monotonic_elapsed_sec(row, origin_ns)
        write_epoch = optional_int(row.get("max_write_epoch"))
        committed_epoch = optional_int(row.get("max_committed_epoch"))
        commit_lag = optional_int(row.get("commit_lag"))
        if ts is None or write_epoch is None or committed_epoch is None:
            continue
        rows.append((ts, write_epoch, committed_epoch, commit_lag if commit_lag is not None else "", panel_info["primary_tracked_path"]))
    return rows


def build_barrier_window_rows(panel_info: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    origin_ns = runtime_panel_origin_ns(panel_info)
    if origin_ns is None:
        return []
    barrier_window = runtime_barrier_window(panel_info, origin_ns)
    if barrier_window is None:
        return []
    start_ts, end_ts = barrier_window
    rows: List[Tuple[Any, ...]] = []
    for source_name, source_rows, series_names in (
        ("pool", panel_info["primary_pool_rows"], ("dirty_pages", "free_pages", "sync_gap")),
        ("mechanism", panel_info["mechanism_rows"], ("mpu_queue_pending", "mpu_queue_inflight")),
    ):
        for row in source_rows:
            ts = monotonic_elapsed_sec(row, origin_ns)
            if ts is None or ts < start_ts or ts > end_ts:
                continue
            for series_name in series_names:
                value = optional_float(row.get(series_name))
                if value is None:
                    continue
                rows.append((source_name, series_name, ts, value, start_ts, end_ts))
    return rows


def summarize_request_mix(workload: str, panel_info: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    mechanism_rows = panel_info["mechanism_rows"]
    if not mechanism_rows:
        return []
    upload_part_requests = max((optional_float(row.get("upload_part_requests")) or 0.0) for row in mechanism_rows)
    range_get_requests = max((optional_float(row.get("range_get_requests")) or 0.0) for row in mechanism_rows)
    range_get_bytes = max((optional_float(row.get("range_get_bytes")) or 0.0) for row in mechanism_rows)
    read_miss_total = max((optional_float(row.get("event_read_miss_total")) or 0.0) for row in mechanism_rows)
    return [
        (workload, "upload_part_requests", upload_part_requests),
        (workload, "range_get_requests", range_get_requests),
        (workload, "range_get_bytes_mib", range_get_bytes / (1024.0 * 1024.0)),
        (workload, "event_read_miss_total", read_miss_total),
    ]


def load_recovery_lifecycle(recovery_dir: pathlib.Path) -> Dict[str, Any]:
    result = safe_load_json(recovery_dir / "result.json")
    if not result:
        return {}
    lifecycle_events_path = resolve_run_artifact_path(
        result.get("lifecycle_events_file") or "lifecycle_events.jsonl",
        run_dir=recovery_dir,
    )
    lifecycle_summary_path = resolve_run_artifact_path(
        result.get("lifecycle_summary_file") or "lifecycle_summary.json",
        run_dir=recovery_dir,
    )
    events = safe_read_jsonl(lifecycle_events_path)
    summary = safe_load_json(lifecycle_summary_path)
    snapshots: Dict[str, Dict[str, Any]] = {}
    for item in result.get("phase_snapshots") or []:
        path_text = str(item.get("path") or "").strip()
        phase_name = str(item.get("phase") or "").strip()
        if not path_text or not phase_name:
            continue
        snapshot = safe_load_json(
            resolve_run_artifact_path(path_text, run_dir=recovery_dir, fallback_subdir="phase_snapshots")
        )
        if snapshot:
            snapshots[phase_name] = snapshot
    target_file = str(result.get("target_file") or "").strip()
    fault_info = result.get("fault") or {}
    recover_info = result.get("recover") or {}
    worker_info = result.get("worker") or {}
    base_ts = None
    normalized_events: List[Dict[str, Any]] = []
    for event in events:
        ts = event.get("ts_monotonic_ns")
        if not isinstance(ts, int):
            continue
        if base_ts is None:
            base_ts = ts
        event_name = str(event.get("event") or "")
        phase_name = event_name[:-len("_snapshot")] if event_name.endswith("_snapshot") else ""
        snapshot = snapshots.get(phase_name) or {}
        tracked = select_fault_time_file(snapshot, target_file) if snapshot else {}
        pool = snapshot.get("pool") or {}
        owner = snapshot.get("owner") or {}
        sync_request_seq = tracked.get("sync_request_seq", "")
        sync_ack_seq = tracked.get("sync_ack_seq", "")
        max_write_epoch = tracked.get("max_write_epoch", "")
        max_committed_epoch = tracked.get("max_committed_epoch", "")
        sync_gap = ""
        if sync_request_seq not in ("", None) and sync_ack_seq not in ("", None):
            sync_gap = int(sync_request_seq) - int(sync_ack_seq)
        commit_lag = ""
        if max_write_epoch not in ("", None) and max_committed_epoch not in ("", None):
            commit_lag = int(max_write_epoch) - int(max_committed_epoch)
        error_detail = ""
        sync_ack_errno = tracked.get("sync_ack_errno", "")
        if sync_ack_errno not in ("", None, 0, "0"):
            error_detail = f"sync_ack_errno={sync_ack_errno}"
        if event_name.startswith("fault_apply"):
            error_detail = str(fault_info.get("detail") or error_detail)
        elif event_name == "recover_done":
            recover_result = str(recover_info.get("result") or "").strip()
            if recover_result and recover_result not in ("success", "expected_fault"):
                error_detail = recover_result
        elif event_name == "run_end" and str((result.get("final") or {}).get("result") or "").upper() == "FAIL":
            error_detail = first_non_empty(worker_info.get("error"), recover_info.get("result"), fault_info.get("detail"), error_detail)
        annotation_parts: List[str] = []
        if event_name.endswith("_snapshot"):
            annotation_parts.extend(
                part
                for part in (
                    f"state={str((snapshot.get('system_state') or {}).get('name') or '')}" if snapshot else "",
                    f"session={snapshot.get('session_id')}" if snapshot.get("session_id") not in ("", None) else "",
                    f"sync={sync_request_seq}/{sync_ack_seq}" if sync_request_seq not in ("", None) and sync_ack_seq not in ("", None) else "",
                    f"epoch={max_write_epoch}/{max_committed_epoch}" if max_write_epoch not in ("", None) and max_committed_epoch not in ("", None) else "",
                    f"dirty={tracked.get('dirty_pages')}" if tracked.get("dirty_pages") not in ("", None) else "",
                    f"orphans={pool.get('dirty_orphan_files')}" if pool.get("dirty_orphan_files") not in ("", None) else "",
                )
                if part
            )
        elif event_name.startswith("fault_apply"):
            annotation_parts.append("fault_applied")
        elif event_name == "restart_takeover_ready":
            annotation_parts.append("takeover_ready")
        elif event_name == "restart_ready":
            annotation_parts.append("worker_ready_again")
        annotation = " ".join(annotation_parts)
        normalized_events.append(
            {
                "event": event_name,
                "phase": str(event.get("phase") or ""),
                "ts_monotonic_ns": ts,
                "ts_since_start_sec": round((ts - base_ts) / 1_000_000_000.0, 6),
                "annotation": annotation,
                "event_category": (
                    "snapshot"
                    if event_name.endswith("_snapshot")
                    else "fault"
                    if "fault" in event_name
                    else "recover"
                    if "recover" in event_name
                    else "restart"
                    if "restart" in event_name
                    else "runtime"
                ),
                "error_detail": error_detail,
                "session_id": snapshot.get("session_id", ""),
                "system_state": str((snapshot.get("system_state") or {}).get("name") or ""),
                "dirty_orphan_files": pool.get("dirty_orphan_files", ""),
                "tracked_path": tracked.get("filename", ""),
                "sync_request_seq": sync_request_seq,
                "sync_ack_seq": sync_ack_seq,
                "sync_gap": sync_gap,
                "sync_ack_errno": sync_ack_errno,
                "resident_pages": tracked.get("resident_pages", ""),
                "dirty_pages": tracked.get("dirty_pages", ""),
                "pinned_pages": tracked.get("pinned_pages", ""),
                "max_write_epoch": max_write_epoch,
                "max_committed_epoch": max_committed_epoch,
                "commit_lag": commit_lag,
                "owner_status": owner.get("status", ""),
                "owner_heartbeat_age_ms": owner.get("heartbeat_age_ms", ""),
                "owner_takeover_eligible": owner.get("takeover_eligible", ""),
            }
        )
    return {
        "recovery_dir": recovery_dir,
        "result": result,
        "summary": summary,
        "events": normalized_events,
        "snapshots": snapshots,
        "lifecycle_events_path": lifecycle_events_path,
        "lifecycle_summary_path": lifecycle_summary_path,
    }


def select_ke6_runtime_lifecycle(ke6_dir: pathlib.Path) -> Optional[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
    result = safe_load_json(ke6_dir / "result.json")
    if not result:
        return None
    preferred = (
        "runtime_netem_blackhole",
        "endpoint_unreachable",
        "bucket_invalid",
        "object_missing",
        "kill_write",
        "kill_barrier",
        "kill_close",
    )
    scenarios = [item for item in (result.get("scenarios") or []) if isinstance(item, dict)]
    scenarios.sort(key=lambda item: preferred.index(str(item.get("scenario") or "")) if str(item.get("scenario") or "") in preferred else len(preferred))
    for scenario in scenarios:
        if str(scenario.get("scenario_result") or "").upper() != "PASS":
            continue
        lifecycle_path = pathlib.Path(str(scenario.get("lifecycle_events_file") or "").strip())
        if not lifecycle_path.is_file():
            decision_file = pathlib.Path(str(scenario.get("decision_file") or "").strip())
            if decision_file.is_file():
                candidate = decision_file.parent / "lifecycle_events.jsonl"
                if candidate.is_file():
                    lifecycle_path = candidate
        if not lifecycle_path.is_file():
            continue
        scenario_dir = lifecycle_path.parent
        lifecycle = load_recovery_lifecycle(scenario_dir)
        if lifecycle:
            return str(scenario.get("scenario") or scenario_dir.name), scenario, lifecycle
    return None


def build_lifecycle_export_rows(lifecycle: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    rows: List[Tuple[Any, ...]] = []
    for row in lifecycle.get("events") or []:
        rows.append(
            (
                row.get("event", ""),
                row.get("phase", ""),
                row.get("event_category", ""),
                row.get("ts_since_start_sec", ""),
                row.get("annotation", ""),
                row.get("error_detail", ""),
                row.get("session_id", ""),
                row.get("system_state", ""),
                row.get("dirty_orphan_files", ""),
                row.get("tracked_path", ""),
                row.get("sync_request_seq", ""),
                row.get("sync_ack_seq", ""),
                row.get("sync_gap", ""),
                row.get("sync_ack_errno", ""),
                row.get("resident_pages", ""),
                row.get("dirty_pages", ""),
                row.get("pinned_pages", ""),
                row.get("max_write_epoch", ""),
                row.get("max_committed_epoch", ""),
                row.get("commit_lag", ""),
                row.get("owner_status", ""),
                row.get("owner_heartbeat_age_ms", ""),
                row.get("owner_takeover_eligible", ""),
            )
        )
    return rows


def build_abnormal_case_snapshot_rows(scenario_name: str,
                                      scenario_row: Dict[str, Any],
                                      lifecycle: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    rows: List[Tuple[Any, ...]] = []
    for row in lifecycle.get("events") or []:
        event_name = str(row.get("event") or "")
        if not event_name.endswith("_snapshot"):
            continue
        rows.append(
            (
                scenario_name,
                scenario_row.get("fault_class", ""),
                scenario_row.get("fault_stage", ""),
                scenario_row.get("fault_observed_stage", ""),
                scenario_row.get("scenario_result", ""),
                event_name,
                row.get("phase", ""),
                row.get("ts_since_start_sec", ""),
                row.get("session_id", ""),
                row.get("system_state", ""),
                row.get("sync_request_seq", ""),
                row.get("sync_ack_seq", ""),
                row.get("sync_gap", ""),
                row.get("sync_ack_errno", ""),
                row.get("resident_pages", ""),
                row.get("dirty_pages", ""),
                row.get("pinned_pages", ""),
                row.get("max_write_epoch", ""),
                row.get("max_committed_epoch", ""),
                row.get("commit_lag", ""),
                row.get("dirty_orphan_files", ""),
                row.get("owner_status", ""),
                row.get("owner_heartbeat_age_ms", ""),
                row.get("owner_takeover_eligible", ""),
                row.get("tracked_path", ""),
                relpath(lifecycle["recovery_dir"]),
            )
        )
    return rows


def svg_abnormal_case_snapshot_figure(title: str,
                                      events: Sequence[Dict[str, Any]],
                                      *,
                                      subtitle: str = "") -> str:
    snapshot_events = [row for row in events if str(row.get("event") or "").endswith("_snapshot")]
    if not snapshot_events:
        return ""

    phase_label_map = {
        "before_kill_snapshot": "故障前",
        "after_kill_snapshot": "故障后",
        "after_recover_snapshot": "恢复后",
        "after_restart_ready_snapshot": "重启就绪",
    }
    phase_color_map = {
        "before_kill_snapshot": "#2563eb",
        "after_kill_snapshot": "#b45309",
        "after_recover_snapshot": "#0f766e",
        "after_restart_ready_snapshot": "#7c3aed",
    }

    width = 1380
    height = 430
    margin_l = 60
    margin_r = 60
    margin_t = 92
    card_gap = 20
    card_w = (width - margin_l - margin_r - card_gap * (len(snapshot_events) - 1)) / max(1, len(snapshot_events))
    card_h = 230
    card_y = 130
    title_y = 34
    subtitle_y = 58
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="{title_y}" text-anchor="middle" font-size="24" font-family="{TITLE_FONT_FAMILY}">{svg_escape(title)}</text>',
    ]
    if subtitle:
        lines.append(
            f'<text x="{width/2:.1f}" y="{subtitle_y}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(subtitle)}</text>'
        )

    axis_y = card_y - 34
    lines.append(
        f'<line x1="{margin_l:.1f}" y1="{axis_y:.1f}" x2="{width - margin_r:.1f}" y2="{axis_y:.1f}" stroke="#cbd5e1" stroke-width="2"/>'
    )

    for idx, row in enumerate(snapshot_events):
        event_name = str(row.get("event") or "")
        card_x = margin_l + idx * (card_w + card_gap)
        color = phase_color_map.get(event_name, "#1f2937")
        phase_label = phase_label_map.get(event_name, event_name)
        ts_value = optional_float(row.get("ts_since_start_sec"))
        ts_label = f"{ts_value:.2f}s" if ts_value is not None else "NA"
        center_x = card_x + card_w / 2.0
        if idx < len(snapshot_events) - 1:
            next_center_x = card_x + card_w + card_gap + card_w / 2.0
            lines.append(
                f'<line x1="{center_x:.1f}" y1="{axis_y:.1f}" x2="{next_center_x:.1f}" y2="{axis_y:.1f}" stroke="#94a3b8" stroke-width="2"/>'
            )
            lines.append(
                f'<polygon points="{next_center_x - 8:.1f},{axis_y - 5:.1f} {next_center_x:.1f},{axis_y:.1f} {next_center_x - 8:.1f},{axis_y + 5:.1f}" fill="#94a3b8"/>'
            )
        lines.extend(
            [
                f'<circle cx="{center_x:.1f}" cy="{axis_y:.1f}" r="6" fill="{color}"/>',
                f'<text x="{center_x:.1f}" y="{axis_y - 12:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#334155">{svg_escape(ts_label)}</text>',
                f'<rect x="{card_x:.1f}" y="{card_y:.1f}" width="{card_w:.1f}" height="{card_h:.1f}" rx="12" fill="#ffffff" stroke="{color}" stroke-width="2"/>',
                f'<rect x="{card_x:.1f}" y="{card_y:.1f}" width="{card_w:.1f}" height="40" rx="12" fill="{color}" opacity="0.10"/>',
                f'<text x="{card_x + 18:.1f}" y="{card_y + 26:.1f}" font-size="16" font-family="{BODY_FONT_FAMILY}" fill="{color}">{svg_escape(phase_label)}</text>',
            ]
        )
        details = [
            f"state={row.get('system_state') or 'NA'}",
            f"session={row.get('session_id') or 'NA'}",
            f"sync={row.get('sync_request_seq') or 'NA'}/{row.get('sync_ack_seq') or 'NA'}  gap={row.get('sync_gap') or 'NA'}",
            f"dirty={row.get('dirty_pages') or 'NA'}  resident={row.get('resident_pages') or 'NA'}",
            f"epoch={row.get('max_write_epoch') or 'NA'}/{row.get('max_committed_epoch') or 'NA'}  lag={row.get('commit_lag') or 'NA'}",
            f"orphans={row.get('dirty_orphan_files') or 'NA'}  owner={row.get('owner_status') or 'NA'}",
        ]
        ack_errno = row.get("sync_ack_errno")
        if ack_errno not in ("", None, 0, "0"):
            details.append(f"sync_ack_errno={ack_errno}")
        tracked_path = str(row.get("tracked_path") or "").strip()
        if tracked_path:
            details.append(f"path={tracked_path}")
        for line_idx, detail in enumerate(details):
            lines.append(
                f'<text x="{card_x + 18:.1f}" y="{card_y + 68 + line_idx * 24:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#0f172a">{svg_escape(detail)}</text>'
            )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def generate_runtime_figure_artifacts(output_dir: pathlib.Path, *, write_auxiliary_figures: bool = True) -> Dict[str, Any]:
    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    figure_paths: List[str] = []
    data_paths: List[str] = []
    sources: Dict[str, Any] = {}
    runtime_output_paths = (
        "data/F14_runtime_overview.csv",
        "data/F17_sync_sequence_timeseries.csv",
        "data/F18_epoch_progress_timeseries.csv",
        "data/F19_barrier_window_timeseries.csv",
        "data/F20_fault_injection_timeline.csv",
        "data/F21_recovery_convergence_timeline.csv",
        "data/F24_object_request_mix.csv",
        "data/F25_recovery_stage_durations.csv",
        "data/X10_abnormal_sample_snapshots.csv",
        "data/X1_sequential_single_run_timeseries.csv",
        "data/X2_random64k_single_run_timeseries.csv",
        "data/X3_mixed_single_run_timeseries.csv",
        "data/X4_pipeline_transform_single_run_timeseries.csv",
        "figures/f14_runtime_overview.svg",
        "figures/f17_sync_sequence.svg",
        "figures/f18_epoch_progress.svg",
        "figures/f19_barrier_window.svg",
        "figures/f20_fault_injection_timeline.svg",
        "figures/f21_recovery_convergence.svg",
        "figures/f24_object_request_mix.svg",
        "figures/f25_recovery_stage_durations.svg",
        "figures/x10_abnormal_sample_snapshots.svg",
        "figures/x1_sequential_single_run.svg",
        "figures/x2_random64k_single_run.svg",
        "figures/x3_mixed_single_run.svg",
        "figures/x4_pipeline_transform_single_run.svg",
    )

    # Paper runtime figures must come from an explicit source set. Many other
    # benchmark runs also emit runtime telemetry manifests, so whole-tree
    # discovery would silently mix unrelated telemetry into the paper bundle.
    runtime_run_dirs = resolve_runtime_manifest_run_dirs(DEFAULT_RUNTIME_TELEMETRY_RUN_DIRS)
    if runtime_run_dirs:
        sources["runtime_telemetry_run_dirs"] = [relpath(path) for path in runtime_run_dirs]

    panel_cache: Dict[str, Dict[str, Any]] = {}
    for workload in ("sequential", "random64k", "mixed", "pipeline_transform"):
        entry = select_runtime_manifest_entry(runtime_run_dirs, workload)
        if not entry:
            continue
        panel_info = build_runtime_panels(entry)
        panel_cache[workload] = panel_info
        sources[f"runtime_{workload}_run_dir"] = relpath(panel_info["run_dir"])

    sequential_panels = panel_cache.get("sequential")
    if sequential_panels is not None:
        runtime_overview = build_runtime_overview(sequential_panels)
        f14_data_path = data_dir / "F14_runtime_overview.csv"
        if runtime_overview:
            write_runtime_overview_csv(f14_data_path, "sequential", runtime_overview)
            data_paths.append(relpath(f14_data_path))
            if write_auxiliary_figures:
                f14_svg = svg_runtime_overview_figure("运行总览", runtime_overview)
                write_paper_figure(
                    output_dir,
                    "figures/f14_runtime_overview.svg",
                    f14_svg,
                    figure_paths,
                    write_auxiliary_figures=write_auxiliary_figures,
                )

        sequential_unified_markers = runtime_panel_markers(sequential_panels)

        f17_rows = build_sync_sequence_rows(sequential_panels)
        if f17_rows:
            f17_data_path = data_dir / "F17_sync_sequence_timeseries.csv"
            write_csv(
                f17_data_path,
                ("ts_since_write_start_sec", "sync_request_seq", "sync_ack_seq", "sync_gap", "tracked_path"),
                f17_rows,
            )
            data_paths.append(relpath(f17_data_path))
            if write_auxiliary_figures:
                f17_svg = svg_panel_line_figure(
                    "同步序列推进",
                    [
                        ("请求与确认序列", {
                            "sync_request_seq": [(float(row[0]), float(row[1])) for row in f17_rows],
                            "sync_ack_seq": [(float(row[0]), float(row[2])) for row in f17_rows],
                        }),
                        ("同步 gap", {"sync_gap": [(float(row[0]), float(row[3])) for row in f17_rows if row[3] != ""]}),
                    ],
                    x_label="相对写开始时间 (s)",
                    markers=sequential_unified_markers,
                )
                write_paper_figure(
                    output_dir,
                    "figures/f17_sync_sequence.svg",
                    f17_svg,
                    figure_paths,
                    write_auxiliary_figures=write_auxiliary_figures,
                )

        f18_rows = build_epoch_progress_rows(sequential_panels)
        if f18_rows:
            f18_data_path = data_dir / "F18_epoch_progress_timeseries.csv"
            write_csv(
                f18_data_path,
                ("ts_since_write_start_sec", "max_write_epoch", "max_committed_epoch", "commit_lag", "tracked_path"),
                f18_rows,
            )
            data_paths.append(relpath(f18_data_path))
            if write_auxiliary_figures:
                f18_svg = svg_panel_line_figure(
                    "页面版本推进",
                    [
                        ("写入与已提交 epoch", {
                            "max_write_epoch": [(float(row[0]), float(row[1])) for row in f18_rows],
                            "max_committed_epoch": [(float(row[0]), float(row[2])) for row in f18_rows],
                        }),
                        ("commit lag", {"commit_lag": [(float(row[0]), float(row[3])) for row in f18_rows if row[3] != ""]}),
                    ],
                    x_label="相对写开始时间 (s)",
                    markers=sequential_unified_markers,
                )
                write_paper_figure(
                    output_dir,
                    "figures/f18_epoch_progress.svg",
                    f18_svg,
                    figure_paths,
                    write_auxiliary_figures=write_auxiliary_figures,
                )

        f19_rows = build_barrier_window_rows(sequential_panels)
        if f19_rows:
            f19_data_path = data_dir / "F19_barrier_window_timeseries.csv"
            write_csv(
                f19_data_path,
                ("source", "series", "ts_since_write_start_sec", "value", "barrier_start_since_write_start_sec", "barrier_end_since_write_start_sec"),
                f19_rows,
            )
            data_paths.append(relpath(f19_data_path))
            if write_auxiliary_figures:
                barrier_start = float(f19_rows[0][4])
                barrier_end = float(f19_rows[0][5])
                f19_panels: List[Tuple[str, Dict[str, List[Tuple[float, float]]]]] = []
                for panel_label, desired_series in (
                    ("同步边界", ("sync_gap", "dirty_pages", "free_pages")),
                    ("后台队列", ("mpu_queue_pending", "mpu_queue_inflight")),
                ):
                    series: Dict[str, List[Tuple[float, float]]] = {}
                    for _, series_name, ts_value, value, _, _ in f19_rows:
                        if series_name in desired_series:
                            series.setdefault(series_name, []).append((float(ts_value), float(value)))
                    if series:
                        f19_panels.append((panel_label, series))
                f19_svg = svg_panel_line_figure(
                    "同步边界收敛",
                    f19_panels,
                    x_label="相对写开始时间 (s)",
                    markers=[(barrier_start, "barrier start", "#b45309"), (barrier_end, "barrier end", "#0f766e")],
                    x_domain=(barrier_start, barrier_end),
                )
                write_paper_figure(
                    output_dir,
                    "figures/f19_barrier_window.svg",
                    f19_svg,
                    figure_paths,
                    write_auxiliary_figures=write_auxiliary_figures,
                )

        x1_data_path = data_dir / "X1_sequential_single_run_timeseries.csv"
        write_runtime_panel_csv(x1_data_path, "sequential", sequential_panels)
        data_paths.append(relpath(x1_data_path))
        if write_auxiliary_figures:
            x1_svg = svg_panel_line_figure("单次 run 时序：sequential", sequential_panels["panels"], markers=sequential_panels["markers"])
            write_paper_figure(
                output_dir,
                "figures/x1_sequential_single_run.svg",
                x1_svg,
                figure_paths,
                write_auxiliary_figures=write_auxiliary_figures,
            )

    for workload, data_name, figure_name, title in (
        ("random64k", "X2_random64k_single_run_timeseries.csv", "x2_random64k_single_run.svg", "单次 run 时序：random64k"),
        ("mixed", "X3_mixed_single_run_timeseries.csv", "x3_mixed_single_run.svg", "单次 run 时序：mixed"),
        ("pipeline_transform", "X4_pipeline_transform_single_run_timeseries.csv", "x4_pipeline_transform_single_run.svg", "单次 run 时序：pipeline_transform"),
    ):
        panel_info = panel_cache.get(workload)
        if panel_info is None:
            continue
        data_path = data_dir / data_name
        write_runtime_panel_csv(data_path, workload, panel_info)
        data_paths.append(relpath(data_path))
        if write_auxiliary_figures:
            svg_text = svg_panel_line_figure(title, panel_info["panels"], markers=panel_info["markers"])
            write_paper_figure(
                output_dir,
                f"figures/{figure_name}",
                svg_text,
                figure_paths,
                write_auxiliary_figures=write_auxiliary_figures,
            )

    request_rows: List[Tuple[Any, ...]] = []
    for workload, panel_info in panel_cache.items():
        request_rows.extend(summarize_request_mix(workload, panel_info))
    if request_rows:
        f24_data_path = data_dir / "F24_object_request_mix.csv"
        write_csv(f24_data_path, ("workload", "metric", "value"), request_rows)
        data_paths.append(relpath(f24_data_path))
        count_rows = [
            (f"{workload}:{metric.replace('_total', '').replace('_', ' ')}", float(value))
            for workload, metric, value in request_rows
            if metric in ("upload_part_requests", "range_get_requests", "event_read_miss_total")
        ]
        if write_auxiliary_figures:
            f24_svg = svg_simple_bar_chart("对象请求组成", count_rows, y_label="请求数")
            write_paper_figure(
                output_dir,
                "figures/f24_object_request_mix.svg",
                f24_svg,
                figure_paths,
                write_auxiliary_figures=write_auxiliary_figures,
            )

    recovery_runtime_dir = discover_latest_child_dir_with_file(DEFAULT_RUNTIME_RECOVERY_SEARCH_ROOT, "lifecycle_summary.json")
    if recovery_runtime_dir is not None:
        sources["runtime_recovery_dir"] = relpath(recovery_runtime_dir)
        recovery_lifecycle = load_recovery_lifecycle(recovery_runtime_dir)
        if recovery_lifecycle:
            lifecycle_rows = build_lifecycle_export_rows(recovery_lifecycle)
            f21_data_path = data_dir / "F21_recovery_convergence_timeline.csv"
            write_csv(
                f21_data_path,
                (
                    "event",
                    "phase",
                    "event_category",
                    "ts_since_start_sec",
                    "annotation",
                    "error_detail",
                    "session_id",
                    "system_state",
                    "dirty_orphan_files",
                    "tracked_path",
                    "sync_request_seq",
                    "sync_ack_seq",
                    "sync_gap",
                    "sync_ack_errno",
                    "resident_pages",
                    "dirty_pages",
                    "pinned_pages",
                    "max_write_epoch",
                    "max_committed_epoch",
                    "commit_lag",
                    "owner_status",
                    "owner_heartbeat_age_ms",
                    "owner_takeover_eligible",
                    "source_run",
                ),
                [
                    (*row, relpath(recovery_runtime_dir))
                    for row in lifecycle_rows
                ],
            )
            data_paths.append(relpath(f21_data_path))
            if write_auxiliary_figures:
                f21_svg = svg_event_timeline(
                    "恢复收敛过程",
                    recovery_lifecycle["events"],
                    subtitle="基于恢复生命周期事件日志的阶段时间线",
                )
                write_paper_figure(
                    output_dir,
                    "figures/f21_recovery_convergence.svg",
                    f21_svg,
                    figure_paths,
                    write_auxiliary_figures=write_auxiliary_figures,
                )

            summary = recovery_lifecycle["summary"]
            duration_rows = [
                ("recover_duration_sec", optional_float(summary.get("recover_duration_sec"))),
                ("restart_takeover_wait_sec", optional_float(summary.get("restart_takeover_wait_sec"))),
                ("verify_duration_sec", optional_float(summary.get("verify_duration_sec"))),
                ("restart_ready_duration_sec", optional_float(summary.get("restart_ready_duration_sec"))),
                ("total_duration_sec", optional_float(summary.get("total_duration_sec"))),
            ]
            compact_duration_rows = [(name, value) for name, value in duration_rows if value is not None]
            if compact_duration_rows:
                f25_data_path = data_dir / "F25_recovery_stage_durations.csv"
                write_csv(
                    f25_data_path,
                    ("stage", "duration_sec", "source_run"),
                    [(name, value, relpath(recovery_runtime_dir)) for name, value in compact_duration_rows],
                )
                data_paths.append(relpath(f25_data_path))
                if write_auxiliary_figures:
                    f25_svg = svg_simple_bar_chart("恢复子阶段耗时", compact_duration_rows, y_label="秒")
                    write_paper_figure(
                        output_dir,
                        "figures/f25_recovery_stage_durations.svg",
                        f25_svg,
                        figure_paths,
                        write_auxiliary_figures=write_auxiliary_figures,
                    )

    ke6_runtime_dir = discover_latest_child_dir_with_file(DEFAULT_RUNTIME_KE6_SEARCH_ROOT, "result.json")
    if ke6_runtime_dir is not None:
        sources["runtime_ke6_dir"] = relpath(ke6_runtime_dir)
        selected = select_ke6_runtime_lifecycle(ke6_runtime_dir)
        if selected is not None:
            scenario_name, scenario_row, lifecycle = selected
            lifecycle_rows = build_lifecycle_export_rows(lifecycle)
            f20_data_path = data_dir / "F20_fault_injection_timeline.csv"
            write_csv(
                f20_data_path,
                (
                    "scenario",
                    "fault_class",
                    "fault_stage",
                    "fault_observed_stage",
                    "scenario_result",
                    "event",
                    "phase",
                    "event_category",
                    "ts_since_start_sec",
                    "annotation",
                    "error_detail",
                    "session_id",
                    "system_state",
                    "dirty_orphan_files",
                    "tracked_path",
                    "sync_request_seq",
                    "sync_ack_seq",
                    "sync_gap",
                    "sync_ack_errno",
                    "resident_pages",
                    "dirty_pages",
                    "pinned_pages",
                    "max_write_epoch",
                    "max_committed_epoch",
                    "commit_lag",
                    "owner_status",
                    "owner_heartbeat_age_ms",
                    "owner_takeover_eligible",
                    "source_run",
                ),
                [
                    (
                        scenario_name,
                        scenario_row.get("fault_class", ""),
                        scenario_row.get("fault_stage", ""),
                        scenario_row.get("fault_observed_stage", ""),
                        scenario_row.get("scenario_result", ""),
                        *row,
                        relpath(lifecycle["recovery_dir"]),
                    )
                    for row in lifecycle_rows
                ],
            )
            data_paths.append(relpath(f20_data_path))
            if write_auxiliary_figures:
                f20_svg = svg_event_timeline(
                    "故障注入演化",
                    lifecycle["events"],
                    subtitle=f"{scenario_name} / {scenario_row.get('fault_class', '')}:{scenario_row.get('fault_stage', '')}",
                )
                write_paper_figure(
                    output_dir,
                    "figures/f20_fault_injection_timeline.svg",
                    f20_svg,
                    figure_paths,
                    write_auxiliary_figures=write_auxiliary_figures,
                )

            x10_rows = build_abnormal_case_snapshot_rows(scenario_name, scenario_row, lifecycle)
            if x10_rows:
                x10_data_path = data_dir / "X10_abnormal_sample_snapshots.csv"
                write_csv(
                    x10_data_path,
                    (
                        "scenario",
                        "fault_class",
                        "fault_stage",
                        "fault_observed_stage",
                        "scenario_result",
                        "event",
                        "phase",
                        "ts_since_start_sec",
                        "session_id",
                        "system_state",
                        "sync_request_seq",
                        "sync_ack_seq",
                        "sync_gap",
                        "sync_ack_errno",
                        "resident_pages",
                        "dirty_pages",
                        "pinned_pages",
                        "max_write_epoch",
                        "max_committed_epoch",
                        "commit_lag",
                        "dirty_orphan_files",
                        "owner_status",
                        "owner_heartbeat_age_ms",
                        "owner_takeover_eligible",
                        "tracked_path",
                        "source_run",
                    ),
                    x10_rows,
                )
                data_paths.append(relpath(x10_data_path))
                if write_auxiliary_figures:
                    x10_svg = svg_abnormal_case_snapshot_figure(
                        "异常样本状态个例",
                        lifecycle["events"],
                        subtitle=f"{scenario_name} / {scenario_row.get('fault_class', '')}:{scenario_row.get('fault_stage', '')}",
                    )
                    write_paper_figure(
                        output_dir,
                        "figures/x10_abnormal_sample_snapshots.svg",
                        x10_svg,
                        figure_paths,
                        write_auxiliary_figures=write_auxiliary_figures,
                    )

    produced_runtime_paths = {
        output_relative_reference(output_dir, path)
        for path in [*figure_paths, *data_paths]
    }
    remove_outputs(output_dir, [path for path in runtime_output_paths if path not in produced_runtime_paths])
    return {
        "figure_paths": figure_paths,
        "data_paths": data_paths,
        "sources": sources,
    }


def build_elapsed_series(rows: Sequence[Dict[str, str]],
                         value_field: str,
                         *,
                         epoch_field: str = "sample_epoch",
                         scale: float = 1.0) -> List[Tuple[float, float]]:
    if not rows:
        return []
    start_epoch = optional_float(rows[0].get(epoch_field))
    if start_epoch is None:
        return []
    series: List[Tuple[float, float]] = []
    for row in rows:
        sample_epoch = optional_float(row.get(epoch_field))
        value = optional_float(row.get(value_field))
        if sample_epoch is None or value is None:
            continue
        series.append(((sample_epoch - start_epoch) / 3600.0, value * scale))
    return series


def build_positive_delta_rate_series(rows: Sequence[Dict[str, str]],
                                     value_field: str,
                                     *,
                                     epoch_field: str = "sample_epoch",
                                     scale: float = 1.0) -> List[Tuple[float, float]]:
    if len(rows) < 2:
        return []
    start_epoch = optional_float(rows[0].get(epoch_field))
    prev_epoch = optional_float(rows[0].get(epoch_field))
    prev_value = optional_float(rows[0].get(value_field))
    if start_epoch is None or prev_epoch is None or prev_value is None:
        return []
    series: List[Tuple[float, float]] = [(0.0, 0.0)]
    for row in rows[1:]:
        sample_epoch = optional_float(row.get(epoch_field))
        value = optional_float(row.get(value_field))
        if sample_epoch is None or value is None:
            continue
        delta_time = sample_epoch - prev_epoch
        if delta_time <= 0:
            prev_epoch = sample_epoch
            prev_value = value
            continue
        delta_value = max(0.0, value - prev_value)
        series.append(((sample_epoch - start_epoch) / 3600.0, (delta_value / delta_time) * scale))
        prev_epoch = sample_epoch
        prev_value = value
    return series


def runtime_step_series(rows: Sequence[Dict[str, str]],
                        value_field: str,
                        mapping: Dict[str, float],
                        *,
                        epoch_field: str = "sample_epoch") -> List[Tuple[float, float]]:
    if not rows:
        return []
    start_epoch = optional_float(rows[0].get(epoch_field))
    if start_epoch is None:
        return []
    series: List[Tuple[float, float]] = []
    for row in rows:
        sample_epoch = optional_float(row.get(epoch_field))
        value = mapping.get(str(row.get(value_field) or "").strip())
        if sample_epoch is None or value is None:
            continue
        series.append(((sample_epoch - start_epoch) / 3600.0, value))
    return series


def runtime_step_path(points: Sequence[Tuple[float, float]],
                      *,
                      x0: float,
                      y0: float,
                      width: float,
                      height: float,
                      min_x: float,
                      max_x: float,
                      min_y: float,
                      max_y: float) -> str:
    if not points:
        return ""

    def to_x(value: float) -> float:
        return x0 + ((value - min_x) / (max_x - min_x)) * width

    def to_y(value: float) -> float:
        return y0 + height - ((value - min_y) / (max_y - min_y)) * height

    commands: List[str] = []
    first_x, first_y = points[0]
    commands.append(f"M {to_x(first_x):.1f} {to_y(first_y):.1f}")
    prev_y = first_y
    for x_value, y_value in points[1:]:
        commands.append(f"L {to_x(x_value):.1f} {to_y(prev_y):.1f}")
        commands.append(f"L {to_x(x_value):.1f} {to_y(y_value):.1f}")
        prev_y = y_value
    return " ".join(commands)


def format_runtime_axis_label(value: float) -> str:
    abs_value = abs(value)
    if abs_value >= 100:
        return f"{value:.0f}"
    if abs_value >= 10:
        return f"{value:.1f}"
    return f"{value:.2f}"


def write_runtime_series_csv(path: pathlib.Path,
                             *,
                             source: str,
                             panels: Sequence[Dict[str, Any]]) -> None:
    rows: List[Tuple[Any, ...]] = []
    for panel in panels:
        panel_title = str(panel.get("title") or "")
        series = panel.get("series")
        if isinstance(series, dict):
            for series_name, points in series.items():
                for elapsed_hours, value in points:
                    rows.append((source, panel_title, series_name, elapsed_hours, value, "measurement", ""))
        elif isinstance(series, list):
            series_name = str(panel.get("series_name") or "value")
            for elapsed_hours, value in series:
                rows.append((source, panel_title, series_name, elapsed_hours, value, "measurement", ""))
        for reference_name, reference_points, _ in panel.get("references", []):
            for elapsed_hours, value in reference_points:
                rows.append((source, panel_title, reference_name, elapsed_hours, value, "reference", ""))
    write_csv(
        path,
        ("source", "panel", "series", "elapsed_hours", "value", "role", "annotation"),
        rows,
    )


def generate_f15_frontend_resource_figure(output_dir: pathlib.Path,
                                          lt2_run_dir: pathlib.Path,
                                          *,
                                          write_auxiliary_figures: bool = True) -> List[str]:
    pool_path = lt2_run_dir / "pool_timeseries.csv"
    if not pool_path.is_file():
        return []
    rows = read_csv_rows(pool_path)
    if not rows:
        return []

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    page_panel = {
        "title": "页池占用与积压",
        "series": {
            "used_pages": build_elapsed_series(rows, "used_pages"),
            "free_pages": build_elapsed_series(rows, "free_pages"),
            "dirty_pages": build_elapsed_series(rows, "dirty_pages"),
            "pinned_pages": build_elapsed_series(rows, "pinned_pages"),
        },
        "colors": {
            "used_pages": "#1d4ed8",
            "free_pages": "#0f766e",
            "dirty_pages": "#b45309",
            "pinned_pages": "#7c3aed",
        },
        "height": 190,
        "references": [],
    }
    threshold_panel = {
        "title": "可用页与背压高低水位",
        "series": {
            "free_pages": build_elapsed_series(rows, "free_pages"),
        },
        "colors": {
            "free_pages": "#0f766e",
        },
        "height": 170,
        "references": [
            ("high watermark", build_elapsed_series(rows, "backpressure_high_pages"), "#b45309"),
            ("low watermark", build_elapsed_series(rows, "backpressure_low_pages"), "#dc2626"),
        ],
    }
    gate_panel = {
        "title": "背压 gate 状态",
        "series": runtime_step_series(
            rows,
            "backpressure_gate_state",
            {"DISABLED": 0.0, "OPEN": 1.0, "THROTTLED": 2.0},
        ),
        "series_name": "backpressure_gate_state",
        "height": 120,
    }
    panels = [page_panel, threshold_panel, gate_panel]
    write_runtime_series_csv(
        output_dir / "data/F15_frontend_resource_evolution.csv",
        source=relpath(pool_path),
        panels=panels,
    )
    if not write_auxiliary_figures:
        return []

    width = 1240
    margin_l = 86
    margin_r = 40
    margin_t = 108
    margin_b = 60
    panel_gap = 34
    total_plot_h = sum(int(panel["height"]) for panel in panels) + panel_gap * (len(panels) - 1)
    height = margin_t + total_plot_h + margin_b + 36
    plot_w = width - margin_l - margin_r

    max_x = 0.0
    for panel in panels:
        if panel.get("series") and isinstance(panel["series"], dict):
            for values in panel["series"].values():
                if values:
                    max_x = max(max_x, max(point[0] for point in values))
        elif panel.get("series"):
            values = panel["series"]
            max_x = max(max_x, max(point[0] for point in values))
        for _, ref_series, _ in panel.get("references", []):
            if ref_series:
                max_x = max(max_x, max(point[0] for point in ref_series))
    if max_x <= 0.0:
        max_x = 1.0

    x_ticks = [max_x * tick / 4.0 for tick in range(5)]

    def map_x(value: float) -> float:
        return margin_l + (value / max_x) * plot_w

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(lines, width, "前端资源演化图组", subtitle="LT2 12 小时长测")

    panel_top = margin_t
    for index, panel in enumerate(panels):
        panel_h = int(panel["height"])
        lines.append(f'<text x="{margin_l:.1f}" y="{panel_top - 10:.1f}" font-size="14" font-family="{BODY_FONT_FAMILY}">{panel["title"]}</text>')
        lines.append(f'<rect x="{margin_l:.1f}" y="{panel_top:.1f}" width="{plot_w:.1f}" height="{panel_h:.1f}" fill="#fffefb" stroke="#e6dfd5"/>')

        if index < len(panels) - 1:
            for tick in x_ticks:
                x = map_x(tick)
                lines.append(f'<line x1="{x:.1f}" y1="{panel_top:.1f}" x2="{x:.1f}" y2="{panel_top + panel_h:.1f}" stroke="#f0ebe2" stroke-width="1"/>')

        if index < 2:
            numeric_series = panel["series"]
            reference_series = panel["references"]
            all_values = [point[1] for values in numeric_series.values() for point in values]
            all_values.extend(point[1] for _, values, _ in reference_series for point in values)
            max_y = max(all_values) if all_values else 1.0
            if max_y <= 0:
                max_y = 1.0
            max_y *= 1.05

            def map_y(value: float) -> float:
                return panel_top + panel_h - (value / max_y) * panel_h

            for tick in range(6):
                value = max_y * tick / 5.0
                y = map_y(value)
                lines.append(f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
                lines.append(f'<text x="{margin_l - 8:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{format_runtime_axis_label(value)}</text>')

            legend_x = margin_l + 8
            legend_y = panel_top + 18
            legend_items: List[Tuple[str, str]] = []
            for name, color in panel["colors"].items():
                legend_items.append((name, color))
            for name, _, color in reference_series:
                legend_items.append((name, color))
            for legend_index, (name, color) in enumerate(legend_items):
                lx = legend_x + legend_index * 140
                dash = ' stroke-dasharray="6 4"' if "watermark" in name else ""
                lines.append(f'<line x1="{lx:.1f}" y1="{legend_y:.1f}" x2="{lx + 18:.1f}" y2="{legend_y:.1f}" stroke="{color}" stroke-width="2"{dash}/>')
                lines.append(f'<text x="{lx + 24:.1f}" y="{legend_y + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{name}</text>')

            for name, values in numeric_series.items():
                if not values:
                    continue
                points = " ".join(f"{map_x(x):.1f},{map_y(y):.1f}" for x, y in values)
                lines.append(f'<polyline points="{points}" fill="none" stroke="{panel["colors"][name]}" stroke-width="1.6"/>')
            for _, values, color in reference_series:
                if not values:
                    continue
                points = " ".join(f"{map_x(x):.1f},{map_y(y):.1f}" for x, y in values)
                lines.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.4" stroke-dasharray="6 4"/>')
        else:
            state_bands = [
                ("DISABLED", 0.0, "#e5e7eb"),
                ("OPEN", 1.0, "#d1fae5"),
                ("THROTTLED", 2.0, "#fed7aa"),
            ]
            state_y = {
                0.0: panel_top + panel_h - (0.0 / 2.0) * panel_h,
                1.0: panel_top + panel_h - (1.0 / 2.0) * panel_h,
                2.0: panel_top + panel_h - (2.0 / 2.0) * panel_h,
            }
            band_h = panel_h / 3.0
            for band_index, (label, _, color) in enumerate(state_bands):
                y = panel_top + panel_h - (band_index + 1) * band_h
                lines.append(f'<rect x="{margin_l:.1f}" y="{y:.1f}" width="{plot_w:.1f}" height="{band_h:.1f}" fill="{color}" fill-opacity="0.45"/>')
                lines.append(f'<text x="{margin_l - 8:.1f}" y="{y + band_h/2 + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{label}</text>')
            for tick in x_ticks:
                x = map_x(tick)
                lines.append(f'<line x1="{x:.1f}" y1="{panel_top:.1f}" x2="{x:.1f}" y2="{panel_top + panel_h:.1f}" stroke="#f0ebe2" stroke-width="1"/>')
            path = runtime_step_path(
                panel["series"],
                x0=margin_l,
                y0=panel_top,
                width=plot_w,
                height=panel_h,
                min_x=0.0,
                max_x=max_x,
                min_y=0.0,
                max_y=2.0,
            )
            if path:
                lines.append(f'<path d="{path}" fill="none" stroke="#7c2d12" stroke-width="1.8"/>')

        if index == len(panels) - 1:
            axis_y = panel_top + panel_h + 18
            for tick in x_ticks:
                x = map_x(tick)
                lines.append(f'<text x="{x:.1f}" y="{axis_y:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{tick:.1f}</text>')
            lines.append(f'<text x="{margin_l + plot_w/2:.1f}" y="{axis_y + 22:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{display_axis_label("elapsed_hours")}</text>')
        panel_top += panel_h + panel_gap

    lines.append("</svg>")
    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/f15_frontend_resource_evolution.svg",
        "\n".join(lines) + "\n",
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def generate_f16_backend_writeback_figure(output_dir: pathlib.Path,
                                          lt2_run_dir: pathlib.Path,
                                          *,
                                          write_auxiliary_figures: bool = True) -> List[str]:
    mechanism_path = lt2_run_dir / "mechanism_timeseries.csv"
    if not mechanism_path.is_file():
        return []
    rows = read_csv_rows(mechanism_path)
    if not rows:
        return []

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    panels = [
        {
            "title": "后台队列与上传并发",
            "height": 180,
            "series": {
                "mpu_queue_pending": build_elapsed_series(rows, "mpu_queue_pending"),
                "mpu_queue_inflight": build_elapsed_series(rows, "mpu_queue_inflight"),
            },
            "colors": {
                "mpu_queue_pending": "#b45309",
                "mpu_queue_inflight": "#1d4ed8",
            },
        },
        {
            "title": "对象请求活动速率（由累计计数差分得到）",
            "height": 180,
            "series": {
                "read_miss_per_s": build_positive_delta_rate_series(rows, "event_read_miss_total"),
                "range_get_req_per_s": build_positive_delta_rate_series(rows, "range_get_requests"),
                "upload_part_req_per_s": build_positive_delta_rate_series(rows, "upload_part_requests"),
            },
            "colors": {
                "read_miss_per_s": "#7c3aed",
                "range_get_req_per_s": "#0f766e",
                "upload_part_req_per_s": "#dc2626",
            },
        },
        {
            "title": "远端读取字节速率",
            "height": 180,
            "series": {
                "range_get_bytes_mib_per_s": build_positive_delta_rate_series(
                    rows,
                    "range_get_bytes",
                    scale=1.0 / (1024.0 * 1024.0),
                ),
            },
            "colors": {
                "range_get_bytes_mib_per_s": "#1f2937",
            },
        },
    ]
    write_runtime_series_csv(
        output_dir / "data/F16_backend_writeback_evolution.csv",
        source=relpath(mechanism_path),
        panels=panels,
    )
    if not write_auxiliary_figures:
        return []

    width = 1240
    margin_l = 86
    margin_r = 40
    margin_t = 108
    margin_b = 60
    panel_gap = 34
    total_plot_h = sum(int(panel["height"]) for panel in panels) + panel_gap * (len(panels) - 1)
    height = margin_t + total_plot_h + margin_b + 36
    plot_w = width - margin_l - margin_r

    max_x = 0.0
    for panel in panels:
        for values in panel["series"].values():
            if values:
                max_x = max(max_x, max(point[0] for point in values))
    if max_x <= 0.0:
        max_x = 1.0
    x_ticks = [max_x * tick / 4.0 for tick in range(5)]

    def map_x(value: float) -> float:
        return margin_l + (value / max_x) * plot_w

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(lines, width, "后台写回演化图组", subtitle="LT2 12 小时长测")

    panel_top = margin_t
    for index, panel in enumerate(panels):
        panel_h = int(panel["height"])
        lines.append(f'<text x="{margin_l:.1f}" y="{panel_top - 10:.1f}" font-size="14" font-family="{BODY_FONT_FAMILY}">{panel["title"]}</text>')
        lines.append(f'<rect x="{margin_l:.1f}" y="{panel_top:.1f}" width="{plot_w:.1f}" height="{panel_h:.1f}" fill="#fffefb" stroke="#e6dfd5"/>')

        all_values = [point[1] for values in panel["series"].values() for point in values]
        max_y = max(all_values) if all_values else 1.0
        if max_y <= 0:
            max_y = 1.0
        max_y *= 1.05

        def map_y(value: float) -> float:
            return panel_top + panel_h - (value / max_y) * panel_h

        for tick in x_ticks:
            x = map_x(tick)
            lines.append(f'<line x1="{x:.1f}" y1="{panel_top:.1f}" x2="{x:.1f}" y2="{panel_top + panel_h:.1f}" stroke="#f0ebe2" stroke-width="1"/>')
        for tick in range(6):
            value = max_y * tick / 5.0
            y = map_y(value)
            lines.append(f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
            lines.append(f'<text x="{margin_l - 8:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{format_runtime_axis_label(value)}</text>')

        legend_x = margin_l + 8
        legend_y = panel_top + 18
        for legend_index, (name, color) in enumerate(panel["colors"].items()):
            lx = legend_x + legend_index * 180
            lines.append(f'<line x1="{lx:.1f}" y1="{legend_y:.1f}" x2="{lx + 18:.1f}" y2="{legend_y:.1f}" stroke="{color}" stroke-width="2"/>')
            lines.append(f'<text x="{lx + 24:.1f}" y="{legend_y + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{name}</text>')

        for name, values in panel["series"].items():
            if not values:
                continue
            points = " ".join(f"{map_x(x):.1f},{map_y(y):.1f}" for x, y in values)
            lines.append(f'<polyline points="{points}" fill="none" stroke="{panel["colors"][name]}" stroke-width="1.6"/>')

        if index == len(panels) - 1:
            axis_y = panel_top + panel_h + 18
            for tick in x_ticks:
                x = map_x(tick)
                lines.append(f'<text x="{x:.1f}" y="{axis_y:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{tick:.1f}</text>')
            lines.append(f'<text x="{margin_l + plot_w/2:.1f}" y="{axis_y + 22:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{display_axis_label("elapsed_hours")}</text>')
        panel_top += panel_h + panel_gap

    lines.append("</svg>")
    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/f16_backend_writeback_evolution.svg",
        "\n".join(lines) + "\n",
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def generate_f22_ablation_contribution_figure(output_dir: pathlib.Path, *, write_auxiliary_figures: bool = True) -> List[str]:
    path = output_dir / "tables/T5_ablation_results.csv"
    if not path.is_file():
        return []
    rows = read_csv_rows(path)
    if not rows:
        return []

    order = [
        ("thesis:sequential", "去掉前端受管状态"),
        ("thesis:sequential", "去掉异步写回"),
        ("thesis:sequential", "改变阶段确认策略"),
        ("realworld:pipeline_transform", "去掉前端受管状态"),
        ("realworld:pipeline_transform", "去掉异步写回"),
        ("realworld:pipeline_transform", "改变阶段确认策略"),
    ]
    label_map = {
        ("thesis:sequential", "去掉前端受管状态"): "顺序大文件-前台状态",
        ("thesis:sequential", "去掉异步写回"): "顺序大文件-后台写回",
        ("thesis:sequential", "改变阶段确认策略"): "顺序大文件-确认时机",
        ("realworld:pipeline_transform", "去掉前端受管状态"): "图像转换流水线-前台状态",
        ("realworld:pipeline_transform", "去掉异步写回"): "图像转换流水线-后台写回",
        ("realworld:pipeline_transform", "改变阶段确认策略"): "图像转换流水线-确认时机",
    }
    row_map = {
        (str(row.get("workload") or ""), str(row.get("ablation_item") or "")): row
        for row in rows
    }
    plotted: List[Tuple[str, str, str, float, float]] = []
    for key in order:
        row = row_map.get(key)
        if not row:
            continue
        throughput_loss = max(0.0, -(optional_float(row.get("throughput_delta_pct")) or 0.0))
        sync_wait_delta = optional_float(row.get("sync_wait_delta_pct")) or 0.0
        plotted.append((label_map[key], key[0], key[1], throughput_loss, sync_wait_delta))
    if not plotted:
        return []

    data_dir = output_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    data_path = data_dir / "F22_ablation_contribution.csv"
    write_csv(
        data_path,
        ("label", "workload", "ablation_item", "throughput_loss_pct", "sync_wait_delta_pct", "source_table"),
        [
            (label, workload, ablation_item, format_num(throughput_loss, 6), format_num(sync_wait_delta, 6), relpath(path))
            for label, workload, ablation_item, throughput_loss, sync_wait_delta in plotted
        ],
    )
    if not write_auxiliary_figures:
        return []

    width = 1260
    height = 178 + len(plotted) * 58
    margin_l = 184
    margin_r = 56
    margin_t = 106
    margin_b = 92
    center_gap = 96
    row_h = 44
    left_w = 380
    right_w = 380
    left_origin = margin_l
    right_origin = margin_l + left_w + center_gap
    max_loss = max(value for _, _, _, value, _ in plotted) or 1.0
    max_wait = max(abs(value) for _, _, _, _, value in plotted) or 1.0
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(lines, width, "消融贡献拆分图")
    section_title_y = FIGURE_SUBTITLE_Y_COMPACT + 10.0
    lines.append(f'<text x="{left_origin + left_w/2:.1f}" y="{section_title_y:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">吞吐下降百分比</text>')
    lines.append(f'<text x="{right_origin + right_w/2:.1f}" y="{section_title_y:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">同步等待变化百分比</text>')

    for idx, (label, _, _, throughput_loss, sync_wait_delta) in enumerate(plotted):
        y = margin_t + idx * row_h
        cy = y + 18
        lines.append(f'<text x="{margin_l - 12:.1f}" y="{cy + 4:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{label}</text>')

        left_bar_w = 0.0 if max_loss <= 0 else (throughput_loss / max_loss) * (left_w - 20)
        lines.append(f'<rect x="{left_origin:.1f}" y="{y:.1f}" width="{left_bar_w:.1f}" height="22" fill="#d97706" rx="3"/>')
        lines.append(f'<text x="{left_origin + left_bar_w + 8:.1f}" y="{cy + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{throughput_loss:.1f}%</text>')

        zero_x = right_origin + right_w / 2.0
        lines.append(f'<line x1="{zero_x:.1f}" y1="{y - 3:.1f}" x2="{zero_x:.1f}" y2="{y + 25:.1f}" stroke="#b8b0a8" stroke-width="1"/>')
        wait_bar_w = 0.0 if max_wait <= 0 else (abs(sync_wait_delta) / max_wait) * ((right_w / 2.0) - 16)
        if sync_wait_delta >= 0:
            bar_x = zero_x
            color = "#b45309"
            value_x = bar_x + wait_bar_w + 8
            anchor = "start"
        else:
            bar_x = zero_x - wait_bar_w
            color = "#0f766e"
            value_x = bar_x - 8
            anchor = "end"
        lines.append(f'<rect x="{bar_x:.1f}" y="{y:.1f}" width="{wait_bar_w:.1f}" height="22" fill="{color}" rx="3"/>')
        lines.append(f'<text x="{value_x:.1f}" y="{cy + 4:.1f}" text-anchor="{anchor}" font-size="11" font-family="{BODY_FONT_FAMILY}">{sync_wait_delta:.1f}%</text>')

    legend_y = height - 42
    lines.extend(
        [
            f'<rect x="{left_origin:.1f}" y="{legend_y - 10:.1f}" width="14" height="14" fill="#d97706" rx="2"/>',
            f'<text x="{left_origin + 20:.1f}" y="{legend_y + 1:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">吞吐下降</text>',
            f'<rect x="{left_origin + 130:.1f}" y="{legend_y - 10:.1f}" width="14" height="14" fill="#b45309" rx="2"/>',
            f'<text x="{left_origin + 150:.1f}" y="{legend_y + 1:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">同步等待增加</text>',
            f'<rect x="{left_origin + 290:.1f}" y="{legend_y - 10:.1f}" width="14" height="14" fill="#0f766e" rx="2"/>',
            f'<text x="{left_origin + 310:.1f}" y="{legend_y + 1:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">同步等待减少</text>',
        ]
    )
    lines.append("</svg>")
    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/f22_ablation_contribution.svg",
        "\n".join(lines) + "\n",
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def generate_f26_applicability_map(output_dir: pathlib.Path,
                                   sweep_dir: pathlib.Path,
                                   *,
                                   write_auxiliary_figures: bool = True) -> List[str]:
    working_rows = read_tsv_rows(sweep_dir / "sweep_summary.tsv") if (sweep_dir / "sweep_summary.tsv").is_file() else []
    if not working_rows or not write_auxiliary_figures:
        return []

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    width = 1220
    height = 596
    margin_l = 150
    margin_t = 128
    cell_w = 240
    cell_h = 90
    columns = [
        ("工作集规模", ("alpha=50", "alpha=95-125", "alpha=150-200")),
        ("阶段长度", ("10m-12h 稳定", "1m 轻微波动", "已测窗口未见强退化")),
        ("同步频率", ("f0 / f32", "f8", "f1")),
        ("后端波动", ("0-5ms", "15ms", "40ms")),
    ]
    row_labels = ["收益保持", "敏感退化", "明显退化"]
    row_colors = ["#d1fae5", "#fef3c7", "#fee2e2"]
    text_colors = ["#065f46", "#92400e", "#991b1b"]

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(lines, width, "成功区间—敏感因素—退化条件地图", subtitle="基于四条真实边界轴的已测点摘要")

    column_label_y = margin_t - 6.0
    for idx, (label, _) in enumerate(columns):
        x = margin_l + idx * cell_w
        lines.append(f'<text x="{x + cell_w/2:.1f}" y="{column_label_y:.1f}" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{label}</text>')

    for row_idx, row_label in enumerate(row_labels):
        y = margin_t + row_idx * cell_h
        lines.append(f'<text x="{margin_l - 18:.1f}" y="{y + cell_h/2 + 5:.1f}" text-anchor="end" font-size="13" font-family="{BODY_FONT_FAMILY}">{row_label}</text>')
        for col_idx, (_, values) in enumerate(columns):
            x = margin_l + col_idx * cell_w
            lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w - 12:.1f}" height="{cell_h - 12:.1f}" fill="{row_colors[row_idx]}" stroke="#d8d1c7" rx="8"/>')
            wrapped = wrap_svg_text(values[row_idx], cell_w - 34.0, 15.0)
            line_gap = 18.0
            start_y = y + cell_h / 2.0 - (len(wrapped) - 1) * line_gap / 2.0 + 6.0
            for line_idx, line in enumerate(wrapped):
                lines.append(
                    f'<text x="{x + (cell_w - 12)/2:.1f}" y="{start_y + line_idx * line_gap:.1f}" text-anchor="middle" font-size="15" font-family="{BODY_FONT_FAMILY}" fill="{text_colors[row_idx]}">{svg_escape(line)}</text>'
                )

    note_y = margin_t + len(row_labels) * cell_h + 30
    note_text = (
        "工作集规模列来自 bpv1 working-set sweep；阶段长度列来自 1m/10m/30m/2h/12h LT2；"
        "同步频率列来自 f0/f1/f8/f32；后端波动列来自 0/5/15/40ms delay sweep。"
    )
    append_wrapped_svg_text(
        lines,
        x=margin_l,
        y=note_y,
        text=note_text,
        max_width=width - margin_l - 40.0,
        font_size=12.0,
        font_family=BODY_FONT_FAMILY,
        fill="#475569",
    )
    lines.append("</svg>")
    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/f26_applicability_map.svg",
        "\n".join(lines) + "\n",
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def resolve_single_run_longrun_recovery_dir(cli_value: Optional[pathlib.Path]) -> Optional[pathlib.Path]:
    if cli_value is not None and str(cli_value).strip():
        return pathlib.Path(cli_value)
    env_value = os.environ.get("H6B2_LONGRUN_RECOVERY_RUN_DIR", "").strip()
    if env_value:
        return pathlib.Path(env_value)
    return None


SINGLE_RUN_LONGRUN_RECOVERY_REQUIRED_FILES: Sequence[str] = (
    "decision.out",
    "real_time_throughput.csv",
    "pool_timeseries.csv",
    "mechanism_timeseries.csv",
    "fault_recovery_timeline.csv",
)


def _kv_int(values: Dict[str, str], key: str) -> Optional[int]:
    raw_value = values.get(key)
    if raw_value is None:
        return None
    try:
        return int(str(raw_value).strip())
    except Exception:
        return None


def _kv_int_list(values: Dict[str, str], key: str) -> List[int]:
    raw_value = values.get(key)
    if raw_value is None:
        return []
    parsed: List[int] = []
    for token in re.split(r"[\s,;]+", str(raw_value).strip()):
        if not token:
            continue
        try:
            parsed.append(int(token))
        except Exception:
            return []
    return parsed


def _kv_float_list(values: Dict[str, str], key: str) -> List[float]:
    raw_value = values.get(key)
    if raw_value is None:
        return []
    parsed: List[float] = []
    for token in re.split(r"[\s,;]+", str(raw_value).strip()):
        if not token:
            continue
        try:
            parsed.append(float(token))
        except Exception:
            return []
    return parsed


def validate_single_run_longrun_recovery_dir(
    run_dir: pathlib.Path,
    *,
    allow_smoke: bool = False,
) -> Tuple[bool, List[str], Dict[str, str]]:
    run_dir = pathlib.Path(run_dir)
    reasons: List[str] = []
    for filename in SINGLE_RUN_LONGRUN_RECOVERY_REQUIRED_FILES:
        path = run_dir / filename
        if not path.is_file():
            reasons.append(f"missing required same-run artifact: {filename}")

    decision = read_key_value_file(run_dir / "decision.out")
    required_flags = (
        "H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK",
        "H6B2_LONGRUN_RECOVERY_ENABLED",
        "H6B2_WINDOW_OK",
        "H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK",
        "H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK",
    )
    for key in required_flags:
        if decision.get(key) != "1":
            reasons.append(f"{key} must be 1")

    target_sec = _kv_int(decision, "H6B2_TARGET_SEC")
    if target_sec is None:
        reasons.append("H6B2_TARGET_SEC missing or invalid")
    elif not allow_smoke and target_sec < 43200:
        reasons.append("H6B2_TARGET_SEC must be at least 43200")

    fault_times = _kv_int_list(decision, "H6B2_FAULT_INJECT_AT_SECS")
    if not fault_times:
        fault_at_sec = _kv_int(decision, "H6B2_FAULT_INJECT_AT_SEC")
        if fault_at_sec is not None:
            fault_times = [fault_at_sec]
    if not fault_times:
        reasons.append("H6B2_FAULT_INJECT_AT_SEC or H6B2_FAULT_INJECT_AT_SECS missing or invalid")
    elif any(value <= 0 for value in fault_times):
        reasons.append("fault inject times must be positive")
    elif target_sec is not None and any(value >= target_sec for value in fault_times):
        reasons.append("fault inject times must be less than H6B2_TARGET_SEC")
    elif not allow_smoke and len(fault_times) == 1 and fault_times[0] != 21600:
        reasons.append("single H6B2_FAULT_INJECT_AT_SEC must be 21600")
    elif not allow_smoke and len(fault_times) > 1 and 21600 not in fault_times:
        reasons.append("multi-fault H6B2_FAULT_INJECT_AT_SECS must include 21600")

    owner_before = decision.get("H6B2_FAULT_RECOVERY_OWNER_SESSION_BEFORE", "").strip()
    owner_after = decision.get("H6B2_FAULT_RECOVERY_OWNER_SESSION_AFTER", "").strip()
    if not owner_before or not owner_after or owner_before == "NA" or owner_after == "NA":
        reasons.append("owner session fields must be present")

    worker_before = _kv_int(decision, "H6B2_FAULT_RECOVERY_WORKER_PID_BEFORE")
    worker_after = _kv_int(decision, "H6B2_FAULT_RECOVERY_WORKER_PID_AFTER")
    if worker_before is None or worker_after is None:
        reasons.append("worker PID fields must be present")
    elif worker_before == worker_after:
        reasons.append("worker PID must change after recovery")
    if decision.get("H6B2_FAULT_RECOVERY_WORKER_PID_SWITCHED") != "1":
        reasons.append("H6B2_FAULT_RECOVERY_WORKER_PID_SWITCHED must be 1")

    if _kv_int(decision, "H6B2_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT") is None:
        reasons.append("H6B2_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT missing or invalid")
    elif (_kv_int(decision, "H6B2_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT") or 0) <= 0:
        reasons.append("H6B2_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT must be positive")

    throughput_rows = read_csv_rows(run_dir / "real_time_throughput.csv") if (run_dir / "real_time_throughput.csv").is_file() else []
    timeline_rows = read_csv_rows(run_dir / "fault_recovery_timeline.csv") if (run_dir / "fault_recovery_timeline.csv").is_file() else []
    if not throughput_rows:
        reasons.append("real_time_throughput.csv must contain at least one sample")
    if not timeline_rows:
        reasons.append("fault_recovery_timeline.csv must contain recovery events")
    else:
        expected_fault_count = _kv_int(decision, "H6B2_FAULT_INJECTION_COUNT") or len(fault_times) or 1
        event_counts: Dict[str, int] = defaultdict(int)
        for row in timeline_rows:
            event_counts[str(row.get("event") or "")] += 1
        events = set(event_counts)
        for event in ("fault_inject_start", "recover_done", "worker_ready_after_recovery"):
            if event not in events:
                reasons.append(f"fault_recovery_timeline.csv missing event: {event}")
            elif event_counts[event] < expected_fault_count:
                reasons.append(f"fault_recovery_timeline.csv must contain {expected_fault_count} {event} events")

    return not reasons, reasons, decision


def _single_run_float(row: Dict[str, str], key: str, fallback: float = 0.0) -> float:
    try:
        return float(str(row.get(key, "")).strip())
    except Exception:
        return fallback


def _single_run_elapsed_sec(row: Dict[str, str]) -> float:
    if str(row.get("bucket_mid_sec", "")).strip():
        return _single_run_float(row, "bucket_mid_sec")
    if str(row.get("elapsed_sec", "")).strip():
        return _single_run_float(row, "elapsed_sec")
    return 0.0


def _single_run_start_epoch(timeline_rows: Sequence[Dict[str, str]]) -> Optional[float]:
    for row in timeline_rows:
        event_epoch = optional_float(row.get("event_epoch"))
        elapsed_sec = optional_float(row.get("elapsed_sec"))
        if event_epoch is not None and elapsed_sec is not None:
            return event_epoch - elapsed_sec
    return None


def svg_f26_single_run_longrun_recovery(
    throughput_rows: Sequence[Dict[str, str]],
    pool_rows: Sequence[Dict[str, str]],
    _mechanism_rows: Sequence[Dict[str, str]],
    timeline_rows: Sequence[Dict[str, str]],
    decision: Dict[str, str],
    *,
    allow_smoke: bool = False,
) -> str:
    width = 1200
    height = 620
    margin_l = 64
    margin_r = 104
    top = 94
    panel_gap = 42
    panel_h = 108
    inset_title_y = 414
    inset_top = 444
    inset_h = 112
    inset_gap = 28
    plot_w = width - margin_l - margin_r
    plot_left = margin_l
    plot_right = plot_left + plot_w
    throughput_top = top
    resource_top = throughput_top + panel_h + panel_gap
    elapsed_secs = [_single_run_elapsed_sec(row) for row in throughput_rows]
    throughputs = [_single_run_float(row, "throughput_mib_per_s") for row in throughput_rows]
    target_sec = _kv_int(decision, "H6B2_TARGET_SEC")
    timeline_events_by_name: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for row in timeline_rows:
        timeline_events_by_name[str(row.get("event") or "")].append(row)
    fault_event_rows = timeline_events_by_name.get("fault_inject_start", [])
    recover_event_rows = timeline_events_by_name.get("recover_done", [])
    ready_event_rows = timeline_events_by_name.get("worker_ready_after_recovery", [])
    fault_injection_count = max(
        _kv_int(decision, "H6B2_FAULT_INJECTION_COUNT") or 0,
        len(fault_event_rows),
        1,
    )
    max_elapsed_sec = max([float(target_sec or 0), *elapsed_secs, 1.0])
    figure_font = "Times New Roman, SimSun, Songti SC, STSong, serif"
    if allow_smoke:
        x_domain = max_elapsed_sec
        window_label = f"{max_elapsed_sec / 60.0:.1f} 分钟验证窗口"
        tick_values = [x_domain * (idx / 5.0) for idx in range(6)]

        def format_x_tick(value: float) -> str:
            minutes = value / 60.0
            if abs(minutes - round(minutes)) < 0.05:
                return f"{int(round(minutes))} 分钟"
            return f"{minutes:.1f} 分钟"

        def event_axis_value(elapsed_sec: float) -> float:
            return elapsed_sec
    else:
        x_domain = max(12.0, float(target_sec or 43200) / 3600.0)
        window_label = "12 小时高压窗口"
        tick_values = [0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0]

        def format_x_tick(value: float) -> str:
            return f"{int(value)} 小时"

        def event_axis_value(elapsed_sec: float) -> float:
            return elapsed_sec / 3600.0
    aggregation_basis_sec = float(target_sec or max_elapsed_sec)
    aggregation_window_sec = 30 if aggregation_basis_sec <= 3600 else 60
    aggregation_label = f"{aggregation_window_sec} 秒"

    def aggregate_window_stats(points: Sequence[Tuple[float, float]]) -> List[Tuple[float, float, float, float]]:
        buckets: Dict[int, List[float]] = defaultdict(list)
        for elapsed_sec, value in points:
            if elapsed_sec < 0:
                continue
            bucket_idx = int(elapsed_sec // aggregation_window_sec)
            buckets[bucket_idx].append(value)
        aggregated: List[Tuple[float, float, float, float]] = []
        for bucket_idx in sorted(buckets):
            values = buckets[bucket_idx]
            if not values:
                continue
            bucket_mid_sec = min((bucket_idx + 0.5) * aggregation_window_sec, max_elapsed_sec)
            aggregated.append((bucket_mid_sec, min(values), fmean(values), max(values)))
        return aggregated

    def aggregate_window_mean(points: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
        return [(mid_sec, mean_value) for mid_sec, _min_value, mean_value, _max_value in aggregate_window_stats(points)]

    throughput_samples = [(_single_run_elapsed_sec(row), _single_run_float(row, "throughput_mib_per_s")) for row in throughput_rows]
    throughput_mean_points = [
        (event_axis_value(elapsed_sec), value)
        for elapsed_sec, value in aggregate_window_mean(throughput_samples)
        if 0.0 <= event_axis_value(elapsed_sec) <= x_domain
    ]
    max_tp = max([1.0, *throughputs, *[value for _, value in throughput_mean_points]]) * 1.22

    def map_x(value: float) -> float:
        return plot_left + (value / x_domain) * plot_w

    def map_y(value: float, panel_top: float, y_max: float, plot_h: float = panel_h) -> float:
        return panel_top + plot_h - (value / y_max) * plot_h

    def polyline(points: Sequence[Tuple[float, float]]) -> str:
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in points)

    def polygon(points: Sequence[Tuple[float, float]]) -> str:
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in points)

    recovery_duration_values = _kv_float_list(decision, "H6B2_FAULT_RECOVERY_DURATION_SECS")
    recovery_duration = (
        max(recovery_duration_values)
        if recovery_duration_values
        else (optional_float(decision.get("H6B2_FAULT_RECOVERY_DURATION_SEC")) or 0.0)
    )
    start_epoch = _single_run_start_epoch(timeline_rows)

    def resource_elapsed(row: Dict[str, str]) -> Optional[float]:
        if str(row.get("elapsed_sec", "")).strip():
            return _single_run_float(row, "elapsed_sec")
        sample_epoch = optional_float(row.get("sample_epoch"))
        if sample_epoch is None or start_epoch is None:
            return None
        return sample_epoch - start_epoch

    def common_positive_float(rows: Sequence[Dict[str, str]], key: str) -> Optional[float]:
        counts: Dict[float, int] = defaultdict(int)
        for row in rows:
            value = optional_float(row.get(key))
            if value is None or value <= 0:
                continue
            counts[float(value)] += 1
        if not counts:
            return None
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]

    used_page_samples: List[Tuple[float, float]] = []
    for row in pool_rows:
        elapsed = resource_elapsed(row)
        if elapsed is None:
            continue
        used_page_samples.append((elapsed, _single_run_float(row, "used_pages")))
    positive_used_page_samples = [(elapsed, value) for elapsed, value in used_page_samples if value > 0.0]
    used_page_plot_samples = positive_used_page_samples or used_page_samples
    used_page_observed_values = [value for _elapsed, value in used_page_plot_samples] or [0.0]
    used_page_observed_min = min(used_page_observed_values)
    used_page_observed_max = max(used_page_observed_values)
    used_page_observed_mean = fmean(used_page_observed_values)
    used_page_spread = used_page_observed_max - used_page_observed_min
    used_page_padding = max(1.0, abs(used_page_observed_max) * 0.10) if used_page_spread <= 0 else max(0.5, used_page_spread * 0.15)
    resource_y_min = max(0.0, used_page_observed_min - used_page_padding)
    resource_y_max = used_page_observed_max + used_page_padding
    if resource_y_max <= resource_y_min:
        resource_y_max = resource_y_min + 1.0
    used_page_envelope = aggregate_window_stats(used_page_plot_samples)
    used_page_mean_points = [
        (event_axis_value(mid_sec), mean_value)
        for mid_sec, _min_value, mean_value, _max_value in used_page_envelope
        if 0.0 <= event_axis_value(mid_sec) <= x_domain
    ]
    high_watermark = common_positive_float(pool_rows, "backpressure_high_pages")
    low_watermark = common_positive_float(pool_rows, "backpressure_low_pages")
    fault_times_from_decision = _kv_int_list(decision, "H6B2_FAULT_INJECT_AT_SECS")
    if not fault_event_rows and not fault_times_from_decision:
        fallback_fault = _kv_int(decision, "H6B2_FAULT_INJECT_AT_SEC")
        if fallback_fault is not None:
            fault_times_from_decision = [fallback_fault]
    fault_events: List[Tuple[float, str]] = []
    for idx, row in enumerate(fault_event_rows, start=1):
        fault_events.append((_single_run_float(row, "elapsed_sec"), f"故障 {idx}" if fault_injection_count > 1 else "故障"))
    if not fault_events:
        for idx, fault_sec in enumerate(fault_times_from_decision, start=1):
            fault_events.append((float(fault_sec), f"故障 {idx}" if len(fault_times_from_decision) > 1 else "故障"))
    fault_events.sort()
    recover_secs = sorted(_single_run_float(row, "elapsed_sec") for row in recover_event_rows)
    ready_secs = sorted(_single_run_float(row, "elapsed_sec") for row in ready_event_rows)

    def recovered_sec_for_fault(index: int, fault_sec: float) -> float:
        if index < len(recover_secs):
            return recover_secs[index]
        if index < len(recovery_duration_values):
            return fault_sec + recovery_duration_values[index]
        return fault_sec + recovery_duration

    def ready_sec_for_fault(index: int, fault_sec: float) -> float:
        if index < len(ready_secs):
            return ready_secs[index]
        return recovered_sec_for_fault(index, fault_sec)

    inset_fault_events = fault_events[:3] if fault_events else []
    if not inset_fault_events:
        inset_fault_events = [(max_elapsed_sec / 2.0, "故障")]
    inset_count = len(inset_fault_events)
    inset_w = (plot_w - inset_gap * max(0, inset_count - 1)) / float(inset_count)
    inset_window_before = 10.0
    inset_window_after = 80.0
    inset_raw_windows: List[List[Tuple[float, float]]] = []
    inset_capacity_windows: List[List[Tuple[float, float]]] = []
    for fault_sec, _label in inset_fault_events:
        window_points = [
            (elapsed_sec - fault_sec, value)
            for elapsed_sec, value in throughput_samples
            if fault_sec - inset_window_before <= elapsed_sec <= fault_sec + inset_window_after
        ]
        window_points.sort()
        inset_raw_windows.append(window_points)
        capacity_points = [
            (elapsed_sec - fault_sec, value)
            for elapsed_sec, value in used_page_plot_samples
            if fault_sec - inset_window_before <= elapsed_sec <= fault_sec + inset_window_after
        ]
        capacity_points.sort()
        inset_capacity_windows.append(capacity_points)
    has_inset_capacity = any(inset_capacity_windows)
    max_inset_tp = max(
        [
            1.0,
            *[
                value
                for window_points in inset_raw_windows
                for _relative_sec, value in window_points
            ],
        ]
    ) * 1.18

    def map_inset_x(relative_sec: float, left: float, inset_width: float) -> float:
        domain = inset_window_before + inset_window_after
        return left + ((relative_sec + inset_window_before) / domain) * inset_width

    def map_inset_y(value: float, top_y: float) -> float:
        return top_y + inset_h - (value / max_inset_tp) * inset_h

    def map_inset_capacity_y(value: float, top_y: float) -> float:
        return top_y + inset_h - ((value - resource_y_min) / (resource_y_max - resource_y_min)) * inset_h

    def map_resource_y(value: float) -> float:
        return resource_top + panel_h - ((value - resource_y_min) / (resource_y_max - resource_y_min)) * panel_h

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
    ]
    lines.append(
        f'<text x="{width / 2:.1f}" y="24" text-anchor="middle" font-size="30" '
        f'font-family="{figure_font}" font-weight="700">单次连续长稳态与恢复</text>'
    )
    lines.append(
        f'<text x="{width / 2:.1f}" y="52" text-anchor="middle" font-size="16" '
        f'font-family="{figure_font}" fill="black">'
        f'{svg_escape(f"{window_label}；故障注入 {fault_injection_count} 次；最大恢复耗时 {format_svg_number(recovery_duration)} 秒")}</text>'
    )

    for panel_top, title, role in (
        (throughput_top, "吞吐量", "global-throughput-panel"),
        (resource_top, "共享页池容量", "global-capacity-panel"),
    ):
        lines.append(f'<g data-role="{role}">')
        lines.append(f'<text x="{plot_left:.1f}" y="{panel_top - 18:.1f}" font-size="18" font-family="{figure_font}" font-weight="700">{svg_escape(title)}</text>')
        lines.append(f'<line x1="{plot_left:.1f}" y1="{panel_top + panel_h:.1f}" x2="{plot_right:.1f}" y2="{panel_top + panel_h:.1f}" stroke="black" stroke-width="1.8"/>')
        lines.append(f'<line x1="{plot_left:.1f}" y1="{panel_top:.1f}" x2="{plot_left:.1f}" y2="{panel_top + panel_h:.1f}" stroke="black" stroke-width="1.8"/>')
        if allow_smoke or panel_top == resource_top:
            for tick in tick_values:
                if tick > x_domain:
                    continue
                x = map_x(float(tick))
                lines.append(f'<line x1="{x:.1f}" y1="{panel_top + panel_h:.1f}" x2="{x:.1f}" y2="{panel_top + panel_h + 7:.1f}" stroke="black" stroke-width="1.1"/>')
                lines.append(f'<text x="{x:.1f}" y="{panel_top + panel_h + 25:.1f}" text-anchor="middle" font-size="14" font-family="{figure_font}">{format_x_tick(float(tick))}</text>')
            if panel_top == resource_top:
                axis_label = "时间（分钟）" if allow_smoke else "时间（小时）"
                lines.append(f'<text x="{(plot_left + plot_right) / 2.0:.1f}" y="{panel_top + panel_h + 52.0:.1f}" text-anchor="middle" font-size="16" font-family="{figure_font}" font-weight="700">{axis_label}</text>')
        lines.append("</g>")

    for tick_value in (0, max_tp / 2.0, max_tp):
        y = map_y(tick_value, throughput_top, max_tp)
        lines.append(f'<text x="{plot_left - 12:.1f}" y="{y + 5:.1f}" text-anchor="end" font-size="14" font-family="{figure_font}">{format_svg_number(tick_value)}</text>')
        lines.append(f'<line x1="{plot_left:.1f}" y1="{y:.1f}" x2="{plot_right:.1f}" y2="{y:.1f}" stroke="gainsboro" stroke-width="1"/>')
    throughput_mapped = [(map_x(x), map_y(value, throughput_top, max_tp)) for x, value in throughput_mean_points]
    if len(throughput_mapped) >= 2:
        lines.append(f'<polyline points="{polyline(throughput_mapped)}" fill="none" stroke="black" stroke-width="3.2" stroke-linejoin="round" stroke-linecap="round"/>')
    lines.append(f'<text x="{plot_right:.1f}" y="{throughput_top - 18.0:.1f}" text-anchor="end" font-size="14" font-family="{figure_font}" fill="dimgray">吞吐趋势，{aggregation_label}滑动平均</text>')

    for tick_value in (resource_y_min, (resource_y_min + resource_y_max) / 2.0, resource_y_max):
        y = map_resource_y(tick_value)
        lines.append(f'<text x="{plot_left - 12:.1f}" y="{y + 5:.1f}" text-anchor="end" font-size="14" font-family="{figure_font}">{format_svg_number(tick_value)}</text>')
        lines.append(f'<line x1="{plot_left:.1f}" y1="{y:.1f}" x2="{plot_right:.1f}" y2="{y:.1f}" stroke="gainsboro" stroke-width="1"/>')
    if low_watermark is not None and high_watermark is not None:
        lines.append(
            f'<text x="{plot_right:.1f}" y="{resource_top - 18.0:.1f}" text-anchor="end" '
            f'font-size="13" font-family="{figure_font}" fill="dimgray">'
            f'水位线：低水位 {format_svg_number(low_watermark)} / 高水位 {format_svg_number(high_watermark)} 页</text>'
        )
    if len(used_page_envelope) >= 2:
        upper_points = [
            (map_x(event_axis_value(mid_sec)), map_resource_y(max_value))
            for mid_sec, _min_value, _mean_value, max_value in used_page_envelope
            if 0.0 <= event_axis_value(mid_sec) <= x_domain
        ]
        lower_points = [
            (map_x(event_axis_value(mid_sec)), map_resource_y(min_value))
            for mid_sec, min_value, _mean_value, _max_value in reversed(used_page_envelope)
            if 0.0 <= event_axis_value(mid_sec) <= x_domain
        ]
        if len(upper_points) >= 2 and len(lower_points) >= 2:
            lines.append(
                f'<polygon points="{polygon([*upper_points, *lower_points])}" fill="lightgray" '
                f'fill-opacity="0.62" stroke="none"/>'
            )
    used_page_mean_mapped = [(map_x(x), map_resource_y(value)) for x, value in used_page_mean_points]
    if len(used_page_mean_mapped) >= 2:
        lines.append(f'<polyline points="{polyline(used_page_mean_mapped)}" fill="none" stroke="black" stroke-width="2.4" stroke-linejoin="round"/>')
    lines.append(f'<text x="{plot_left + 12.0:.1f}" y="{resource_top + 22.0:.1f}" font-size="13" font-family="{figure_font}" fill="black">页池容量，本地观测刻度 + {aggregation_label}最小-最大包络</text>')
    lines.append(
        f'<text data-role="capacity-observed-summary" x="{plot_left + 12.0:.1f}" y="{resource_top + 40.0:.1f}" '
        f'font-size="13" font-family="{figure_font}" fill="black">'
        f'均值 {used_page_observed_mean:.2f} 页；范围 {used_page_observed_min:.2f}-{used_page_observed_max:.2f} 页</text>'
    )

    for idx, (elapsed_sec, label) in enumerate(fault_events):
        x = map_x(event_axis_value(elapsed_sec))
        if x < plot_left or x > plot_right:
            continue
        for panel_top in (throughput_top, resource_top):
            lines.append(f'<line x1="{x:.1f}" y1="{panel_top:.1f}" x2="{x:.1f}" y2="{panel_top + panel_h:.1f}" stroke="black" stroke-width="2.0" stroke-dasharray="7 5"/>')
        triangle_apex_y = throughput_top - 4.0
        triangle_base_y = throughput_top - 15.0
        lines.append(
            f'<polygon data-role="fault-marker-triangle" points="{x:.1f},{triangle_apex_y:.1f} {x - 5.0:.1f},{triangle_base_y:.1f} {x + 5.0:.1f},{triangle_base_y:.1f}" fill="black"/>'
        )
        label_y = throughput_top - 21.0
        label_w = max(64.0, 10.0 * len(label) + 16.0)
        label_h = 22.0
        label_x = max(plot_left + label_w / 2.0 + 3.0, min(plot_right - label_w / 2.0 - 3.0, x))
        lines.append(
            f'<rect data-role="fault-label-bg" x="{label_x - label_w / 2.0:.1f}" y="{label_y - 16.0:.1f}" '
            f'width="{label_w:.1f}" height="{label_h:.1f}" fill="white" fill-opacity="0.88" stroke="none"/>'
        )
        lines.append(f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="middle" font-size="15" font-family="{figure_font}" font-weight="700" fill="black">{svg_escape(label)}</text>')

    lines.append(
        f'<text x="{plot_left:.1f}" y="{inset_title_y:.1f}" font-size="18" '
        f'font-family="{figure_font}" font-weight="700">故障恢复局部窗口</text>'
    )
    for inset_idx, ((fault_sec, _label), raw_points, capacity_points) in enumerate(zip(inset_fault_events, inset_raw_windows, inset_capacity_windows)):
        inset_left = plot_left + inset_idx * (inset_w + inset_gap)
        inset_right = inset_left + inset_w
        ready_sec = ready_sec_for_fault(inset_idx, fault_sec)
        ready_relative = ready_sec - fault_sec
        lines.append('<g data-role="recovery-inset">')
        if inset_idx == 0:
            label_x = max(18.0, inset_left - 34.0)
            label_y = inset_top + inset_h / 2.0
            lines.append(
                f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="middle" font-size="11.5" '
                f'font-family="{figure_font}" fill="dimgray" transform="rotate(-90 {label_x:.1f} {label_y:.1f})">吞吐量（MiB/秒）</text>'
            )
        if has_inset_capacity and inset_idx == inset_count - 1:
            label_x = min(width - 18.0, inset_right + 38.0)
            label_y = inset_top + inset_h / 2.0
            lines.append(
                f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="middle" font-size="11.5" '
                f'font-family="{figure_font}" fill="dimgray" transform="rotate(90 {label_x:.1f} {label_y:.1f})">已用容量（页）</text>'
            )
        lines.append(f'<text x="{inset_left:.1f}" y="{inset_top - 12.0:.1f}" font-size="14" font-family="{figure_font}" font-weight="700">窗口 {inset_idx + 1}</text>')
        lines.append(f'<line x1="{inset_left:.1f}" y1="{inset_top + inset_h:.1f}" x2="{inset_right:.1f}" y2="{inset_top + inset_h:.1f}" stroke="black" stroke-width="1.4"/>')
        lines.append(f'<line x1="{inset_left:.1f}" y1="{inset_top:.1f}" x2="{inset_left:.1f}" y2="{inset_top + inset_h:.1f}" stroke="black" stroke-width="1.4"/>')
        if has_inset_capacity:
            lines.append(f'<line x1="{inset_right:.1f}" y1="{inset_top:.1f}" x2="{inset_right:.1f}" y2="{inset_top + inset_h:.1f}" stroke="dimgray" stroke-width="1.0"/>')
        for tick_value in (0.0, max_inset_tp):
            y = map_inset_y(tick_value, inset_top)
            lines.append(f'<text x="{inset_left - 7.0:.1f}" y="{y + 4.0:.1f}" text-anchor="end" font-size="10.5" font-family="{figure_font}">{format_svg_number(tick_value)}</text>')
            lines.append(f'<line x1="{inset_left:.1f}" y1="{y:.1f}" x2="{inset_right:.1f}" y2="{y:.1f}" stroke="gainsboro" stroke-width="0.8"/>')
        if has_inset_capacity:
            for tick_value in (resource_y_min, resource_y_max):
                y = map_inset_capacity_y(tick_value, inset_top)
                lines.append(f'<line x1="{inset_right:.1f}" y1="{y:.1f}" x2="{inset_right + 5.0:.1f}" y2="{y:.1f}" stroke="dimgray" stroke-width="0.8"/>')
                if inset_idx == inset_count - 1:
                    lines.append(f'<text x="{inset_right + 8.0:.1f}" y="{y + 4.0:.1f}" font-size="10.5" font-family="{figure_font}" fill="dimgray">{format_svg_number(tick_value)}</text>')
        for relative_sec, tick_label in ((-10.0, "-10 秒"), (0.0, "0 秒"), (80.0, "+80 秒")):
            x = map_inset_x(relative_sec, inset_left, inset_w)
            lines.append(f'<line x1="{x:.1f}" y1="{inset_top + inset_h:.1f}" x2="{x:.1f}" y2="{inset_top + inset_h + 5.0:.1f}" stroke="black" stroke-width="0.9"/>')
            lines.append(f'<text x="{x:.1f}" y="{inset_top + inset_h + 21.0:.1f}" text-anchor="middle" font-size="11.5" font-family="{figure_font}">{tick_label}</text>')
        raw_mapped = [
            (map_inset_x(relative_sec, inset_left, inset_w), map_inset_y(value, inset_top))
            for relative_sec, value in raw_points
            if -inset_window_before <= relative_sec <= inset_window_after
        ]
        if len(raw_mapped) >= 2:
            lines.append(
                f'<polyline data-role="raw-throughput-line" points="{polyline(raw_mapped)}" '
                f'fill="none" stroke="black" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/>'
            )
        elif len(raw_mapped) == 1:
            x, y = raw_mapped[0]
            lines.append(f'<line data-role="raw-throughput-line" x1="{x - 1.0:.1f}" y1="{y:.1f}" x2="{x + 1.0:.1f}" y2="{y:.1f}" stroke="black" stroke-width="1.7"/>')
        capacity_mapped = [
            (map_inset_x(relative_sec, inset_left, inset_w), map_inset_capacity_y(value, inset_top))
            for relative_sec, value in capacity_points
            if -inset_window_before <= relative_sec <= inset_window_after
        ]
        if len(capacity_mapped) >= 2:
            lines.append(
                f'<polyline data-role="raw-capacity-line" points="{polyline(capacity_mapped)}" '
                f'fill="none" stroke="dimgray" stroke-width="1.4" stroke-linejoin="round" '
                f'stroke-linecap="round" stroke-dasharray="4 3"/>'
            )
        elif len(capacity_mapped) == 1:
            x, y = capacity_mapped[0]
            lines.append(f'<line data-role="raw-capacity-line" x1="{x - 1.0:.1f}" y1="{y:.1f}" x2="{x + 1.0:.1f}" y2="{y:.1f}" stroke="dimgray" stroke-width="1.4"/>')
        fault_x = map_inset_x(0.0, inset_left, inset_w)
        lines.append(f'<line x1="{fault_x:.1f}" y1="{inset_top:.1f}" x2="{fault_x:.1f}" y2="{inset_top + inset_h:.1f}" stroke="black" stroke-width="1.0" stroke-dasharray="5 4"/>')
        lines.append(f'<text x="{min(inset_right - 18.0, fault_x + 5.0):.1f}" y="{inset_top + 15.0:.1f}" font-size="11.5" font-family="{figure_font}" fill="black">后台进程终止</text>')
        if -inset_window_before <= ready_relative <= inset_window_after:
            ready_x = map_inset_x(ready_relative, inset_left, inset_w)
            ready_label_x = min(inset_right - 4.0, ready_x + 5.0)
            lines.append(f'<line data-role="worker-ready-line" x1="{ready_x:.1f}" y1="{inset_top:.1f}" x2="{ready_x:.1f}" y2="{inset_top + inset_h:.1f}" stroke="dimgray" stroke-width="1.0" stroke-dasharray="5 4"/>')
            lines.append(f'<text x="{ready_label_x:.1f}" y="{inset_top + 31.0:.1f}" font-size="11.5" font-family="{figure_font}" fill="black">服务重新就绪</text>')
        else:
            lines.append(f'<text x="{inset_right - 4.0:.1f}" y="{inset_top + 31.0:.1f}" text-anchor="end" font-size="11.5" font-family="{figure_font}" fill="black">服务重新就绪</text>')
        lines.append("</g>")
    lines.append(f'<text x="{(plot_left + plot_right) / 2.0:.1f}" y="{height - 8.0:.1f}" text-anchor="middle" font-size="14" font-family="{figure_font}" font-weight="700">相对时间（秒）</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def generate_f26_single_run_longrun_recovery(
    output_dir: pathlib.Path,
    run_dir: pathlib.Path,
    *,
    allow_smoke: bool = False,
    write_auxiliary_figures: bool = True,
) -> List[str]:
    output_dir = pathlib.Path(output_dir)
    run_dir = pathlib.Path(run_dir)
    valid, reasons, decision = validate_single_run_longrun_recovery_dir(run_dir, allow_smoke=allow_smoke)
    missing_path = output_dir / "data/F26_single_run_longrun_recovery_missing.csv"
    data_path = output_dir / "data/F26_single_run_longrun_recovery.csv"
    timeline_path = output_dir / "data/F26_single_run_longrun_recovery_timeline.csv"
    caption_path = output_dir / "data/F26_single_run_longrun_recovery_caption.csv"
    figure_path = output_dir / "figures/f26_single_run_longrun_recovery.svg"

    if not valid:
        write_csv(missing_path, ("run_dir", "reason"), [(relpath(run_dir), reason) for reason in reasons])
        remove_outputs(
            output_dir,
            (
                "data/F26_single_run_longrun_recovery.csv",
                "data/F26_single_run_longrun_recovery_timeline.csv",
                "data/F26_single_run_longrun_recovery_caption.csv",
                "figures/f26_single_run_longrun_recovery.svg",
            ),
        )
        return []

    if missing_path.is_file():
        missing_path.unlink()
    throughput_rows = read_csv_rows(run_dir / "real_time_throughput.csv")
    pool_rows = read_csv_rows(run_dir / "pool_timeseries.csv")
    mechanism_rows = read_csv_rows(run_dir / "mechanism_timeseries.csv")
    timeline_rows = read_csv_rows(run_dir / "fault_recovery_timeline.csv")
    write_csv(
        data_path,
        (
            "run_id",
            "bucket_start_sec",
            "bucket_end_sec",
            "bucket_mid_sec",
            "elapsed_hours",
            "workload",
            "completed_mib",
            "throughput_mib_per_s",
            "source_round",
            "source_run",
        ),
        [
            (
                row.get("run_id", decision.get("H6B2_RUN_ID", "")),
                row.get("bucket_start_sec", ""),
                row.get("bucket_end_sec", ""),
                row.get("bucket_mid_sec", ""),
                row.get("elapsed_hours", ""),
                row.get("workload", decision.get("H6B2_BENCH_WORKLOAD", "")),
                row.get("completed_mib", ""),
                row.get("throughput_mib_per_s", ""),
                row.get("source_round", ""),
                relpath(run_dir),
            )
            for row in throughput_rows
        ],
    )
    write_csv(
        timeline_path,
        (
            "run_id",
            "event",
            "phase",
            "event_epoch",
            "event_utc",
            "elapsed_sec",
            "duration_since_prev_sec",
            "recovery_elapsed_sec",
            "worker_pid",
            "owner_session",
            "detail",
            "source_run",
        ),
        [
            (
                row.get("run_id", decision.get("H6B2_RUN_ID", "")),
                row.get("event", ""),
                row.get("phase", ""),
                row.get("event_epoch", ""),
                row.get("event_utc", ""),
                row.get("elapsed_sec", ""),
                row.get("duration_since_prev_sec", ""),
                row.get("recovery_elapsed_sec", ""),
                row.get("worker_pid", ""),
                row.get("owner_session", ""),
                row.get("detail", ""),
                relpath(run_dir),
            )
            for row in timeline_rows
        ],
    )
    write_csv(
        caption_path,
        ("item", "text"),
        (
            (
                "caption",
                "单次 12 小时连续长稳态与故障恢复时序。上方宏观视图展示吞吐趋势与共享页池容量包络；下方局部窗口以故障注入时刻为 0 秒，黑色虚线表示后台进程终止，灰色虚线表示服务重新就绪。",
            ),
            (
                "interpretation",
                "0 秒至吞吐量归零前的维持阶段体现前后台解耦：后台进程终止后，前台应用仍可将写入暂存到共享内存页池与本地缓冲。吞吐量归零对应重建可见清单与切换服务会话的阶段性阻塞；服务重新就绪后，前台吞吐恢复。",
            ),
        ),
    )
    write_text(
        figure_path,
        svg_f26_single_run_longrun_recovery(
            throughput_rows,
            pool_rows,
            mechanism_rows,
            timeline_rows,
            decision,
            allow_smoke=allow_smoke,
        ),
    )
    return [bundle_relpath(output_dir, figure_path)]


def single_run_longrun_recovery_data_paths(output_dir: pathlib.Path) -> List[str]:
    return [
        relative_path
        for relative_path in (
            "data/F26_single_run_longrun_recovery.csv",
            "data/F26_single_run_longrun_recovery_timeline.csv",
            "data/F26_single_run_longrun_recovery_caption.csv",
            "data/F26_single_run_longrun_recovery_missing.csv",
        )
        if (output_dir / relative_path).is_file()
    ]


def generate_f23_workingset_offset_heatmap(output_dir: pathlib.Path,
                                           w4_dir: pathlib.Path,
                                           *,
                                           write_auxiliary_figures: bool = True) -> List[str]:
    event_paths = sorted(w4_dir.glob("suite_runs/w4/*/logs/tachyon_single_update_*.events.jsonl"))
    if not event_paths:
        return []

    raw_rows: List[Tuple[Any, ...]] = []
    max_offset_end = 0
    prepare_boundaries: List[float] = []
    x_bins = 24
    y_bins = 16
    heat: Dict[Tuple[int, int], int] = defaultdict(int)

    for event_path in event_paths:
        events = safe_read_jsonl(event_path)
        write_events = [event for event in events if str(event.get("event") or "") == "data_write"]
        if not write_events:
            continue
        sample_label = event_path.parent.parent.name
        max_ts = max(optional_float(event.get("ts_us")) or 0.0 for event in write_events)
        if max_ts <= 0.0:
            continue
        prepare_candidates = [
            (optional_float(event.get("ts_us")) or 0.0)
            for event in write_events
            if str(event.get("phase") or "") == "prepare"
        ]
        prepare_ts = max(prepare_candidates) if prepare_candidates else 0.0
        prepare_boundaries.append(prepare_ts / max_ts)
        for event in write_events:
            ts_us = optional_float(event.get("ts_us"))
            offset_bytes = optional_int(event.get("offset_bytes"))
            length_bytes = optional_int(event.get("length_bytes"))
            if ts_us is None or offset_bytes is None:
                continue
            if length_bytes is None:
                length_bytes = 0
            max_offset_end = max(max_offset_end, offset_bytes + length_bytes)
            time_pct = ts_us / max_ts
            raw_rows.append(
                (
                    sample_label,
                    relpath(event_path),
                    str(event.get("phase") or ""),
                    format_num(ts_us, 3),
                    format_num(time_pct * 100.0, 6),
                    offset_bytes,
                    format_num(offset_bytes / (1024.0 * 1024.0), 6),
                    length_bytes,
                )
            )

    if not raw_rows or max_offset_end <= 0:
        return []

    for _, _, _, _, time_pct_text, offset_bytes, _, _ in raw_rows:
        time_pct = float(time_pct_text) / 100.0
        x_bin = min(x_bins - 1, int(time_pct * x_bins))
        y_bin = min(y_bins - 1, int((float(offset_bytes) / float(max_offset_end)) * y_bins))
        heat[(y_bin, x_bin)] += 1

    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    data_path = data_dir / "F23_workingset_offset_heatmap.csv"
    write_csv(
        data_path,
        (
            "sample_label",
            "source_event_log",
            "phase",
            "ts_us",
            "normalized_time_pct",
            "offset_bytes",
            "offset_mib",
            "length_bytes",
        ),
        raw_rows,
    )
    if not write_auxiliary_figures:
        return []

    width = 1360
    height = 792
    margin_l = 148
    margin_r = 148
    margin_t = 116
    margin_b = 156
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    cell_w = plot_w / x_bins
    cell_h = plot_h / y_bins
    max_count = max(heat.values()) if heat else 1
    prepare_boundary = fmean(prepare_boundaries) if prepare_boundaries else 0.5

    def cell_color(count: int) -> str:
        ratio = 0.0 if max_count <= 0 else min(1.0, count / max_count)
        start = (255, 247, 237)
        end = (180, 83, 9)
        rgb = tuple(int(start[idx] + (end[idx] - start[idx]) * ratio) for idx in range(3))
        return f"rgb({rgb[0]},{rgb[1]},{rgb[2]})"

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<rect x="{margin_l:.1f}" y="{margin_t:.1f}" width="{plot_w:.1f}" height="{plot_h:.1f}" fill="#fffefb" stroke="#e7dccd"/>',
    ]
    append_svg_title_block(
        lines,
        width,
        "工作集/偏移访问热力图",
        subtitle="横轴为执行进度，纵轴为文件位置，颜色越深表示访问越集中",
    )

    for y_bin in range(y_bins):
        for x_bin in range(x_bins):
            count = heat.get((y_bin, x_bin), 0)
            x = margin_l + x_bin * cell_w
            y = margin_t + (y_bins - 1 - y_bin) * cell_h
            lines.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w + 0.4:.1f}" height="{cell_h + 0.4:.1f}" fill="{cell_color(count)}" stroke="#f4ede4" stroke-width="0.5"/>'
            )

    boundary_x = margin_l + prepare_boundary * plot_w
    lines.append(f'<line x1="{boundary_x:.1f}" y1="{margin_t:.1f}" x2="{boundary_x:.1f}" y2="{margin_t + plot_h:.1f}" stroke="#0f766e" stroke-width="2" stroke-dasharray="6 5"/>')
    lines.append(f'<text x="{boundary_x + 8:.1f}" y="{margin_t + 18:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#0f766e">prepare / update 分界</text>')

    for tick in range(5):
        tick_pct = tick / 4.0
        x = margin_l + tick_pct * plot_w
        lines.append(f'<line x1="{x:.1f}" y1="{margin_t + plot_h:.1f}" x2="{x:.1f}" y2="{margin_t + plot_h + 6:.1f}" stroke="#6b7280"/>')
        lines.append(f'<text x="{x:.1f}" y="{margin_t + plot_h + 24:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{int(tick_pct * 100)}%</text>')
    x_axis_label_y = margin_t + plot_h + 52.0
    lines.append(
        f'<text x="{margin_l + plot_w/2:.1f}" y="{x_axis_label_y:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">归一化执行时间</text>'
    )

    offset_step_mib = (max_offset_end / (1024.0 * 1024.0)) / y_bins
    for tick in range(5):
        tick_ratio = tick / 4.0
        y = margin_t + plot_h - tick_ratio * plot_h
        label_mib = tick_ratio * (max_offset_end / (1024.0 * 1024.0))
        lines.append(f'<line x1="{margin_l - 6:.1f}" y1="{y:.1f}" x2="{margin_l:.1f}" y2="{y:.1f}" stroke="#6b7280"/>')
        lines.append(f'<text x="{margin_l - 10:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{label_mib:.0f}</text>')
    y_axis_label_x = 46.0
    lines.append(
        f'<text x="{y_axis_label_x:.1f}" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 {y_axis_label_x:.1f} {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">文件偏移 (MiB)</text>'
    )

    legend_x = width - margin_r + 18
    legend_y = margin_t
    legend_h = 220
    for idx in range(100):
        ratio = idx / 99.0
        y = legend_y + legend_h - (idx + 1) * (legend_h / 100.0)
        lines.append(f'<rect x="{legend_x:.1f}" y="{y:.1f}" width="18" height="{legend_h / 100.0 + 0.6:.1f}" fill="{cell_color(int(ratio * max_count))}" stroke="none"/>')
    lines.append(f'<rect x="{legend_x:.1f}" y="{legend_y:.1f}" width="18" height="{legend_h:.1f}" fill="none" stroke="#d6cdbf"/>')
    lines.append(f'<text x="{legend_x + 9:.1f}" y="{legend_y - 10:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">访问计数</text>')
    lines.append(f'<text x="{legend_x + 26:.1f}" y="{legend_y + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{max_count}</text>')
    lines.append(f'<text x="{legend_x + 26:.1f}" y="{legend_y + legend_h:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">0</text>')
    note_y = x_axis_label_y + 40.0
    note = f"聚合样本数={len(event_paths)}；纵向分箱约 {offset_step_mib:.1f} MiB/格；原始事件行数={len(raw_rows)}。"
    append_wrapped_svg_text(
        lines,
        x=margin_l,
        y=note_y,
        text=note,
        max_width=plot_w - 20.0,
        font_size=12.0,
        font_family=BODY_FONT_FAMILY,
        fill="#475569",
    )
    lines.append("</svg>")

    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/f23_workingset_offset_heatmap.svg",
        "\n".join(lines) + "\n",
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def _parse_x8_coord(row: Dict[str, str], key: str, *, context: str) -> int:
    raw = str(row.get(key) or "").strip()
    if not raw:
        raise RuntimeError(f"X8 canonical summary malformed: missing {key} ({context})")
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"X8 canonical summary malformed: non-integer {key}={raw} ({context})") from exc


def _load_validated_x8_rows(sweep_dir: pathlib.Path) -> List[Dict[str, str]]:
    summary_path = sweep_dir / "sweep_summary.csv"
    summary_json_path = sweep_dir / "sweep_summary.json"
    decision_path = sweep_dir / "decision.out"
    plan_path = sweep_dir / "plan.csv"
    required_paths = (summary_path, summary_json_path, decision_path, plan_path)
    missing = [str(path) for path in required_paths if not path.is_file()]
    if missing:
        raise RuntimeError(f"X8 canonical artifacts missing: {', '.join(missing)}")
    if read_env_key(decision_path, "X8_JOINT_SWEEP_STATUS") != "SUCCESS":
        raise RuntimeError(f"X8 decision status is not SUCCESS: {decision_path}")

    expected_points = {
        (ws, fsync)
        for ws in X8_EXPECTED_WORKING_SET_MIB
        for fsync in X8_EXPECTED_FSYNC_INTERVAL_OPS
    }

    plan_rows = read_csv_rows(plan_path)
    if not plan_rows:
        raise RuntimeError(f"X8 canonical plan is empty: {plan_path}")
    plan_points_list = [
        (
            _parse_x8_coord(row, "working_set_mib", context=f"plan.csv line {idx}"),
            _parse_x8_coord(row, "fsync_interval_ops", context=f"plan.csv line {idx}"),
        )
        for idx, row in enumerate(plan_rows, start=2)
    ]
    if len(plan_points_list) != len(expected_points):
        raise RuntimeError(
            "X8 canonical plan row count mismatch: "
            f"expected={len(expected_points)} actual={len(plan_points_list)}"
        )
    plan_points = set(plan_points_list)
    if len(plan_points) != len(plan_points_list):
        raise RuntimeError(f"X8 canonical plan has duplicate point rows: {plan_path}")
    if plan_points != expected_points:
        raise RuntimeError(
            "X8 canonical plan point set mismatch: "
            f"expected={sorted(expected_points)} actual={sorted(plan_points)}"
        )

    success_rows = [row for row in read_csv_rows(summary_path) if str(row.get("status") or "").upper() == "SUCCESS"]
    if len(success_rows) != len(expected_points):
        raise RuntimeError(
            f"X8 canonical summary row count mismatch: expected={len(expected_points)} actual={len(success_rows)}"
        )
    summary_points = {
        (
            _parse_x8_coord(row, "working_set_mib", context=f"sweep_summary.csv line {idx}"),
            _parse_x8_coord(row, "fsync_interval_ops", context=f"sweep_summary.csv line {idx}"),
        )
        for idx, row in enumerate(success_rows, start=2)
    }
    if summary_points != expected_points:
        raise RuntimeError(
            "X8 canonical summary point set mismatch: "
            f"expected={sorted(expected_points)} actual={sorted(summary_points)}"
        )

    try:
        summary_payload = load_json(summary_json_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"X8 canonical summary json unreadable: {summary_json_path}") from exc
    if not isinstance(summary_payload, dict) or not summary_payload:
        raise RuntimeError(f"X8 canonical summary json is not a non-empty object: {summary_json_path}")
    if str(summary_payload.get("status") or "").upper() != "SUCCESS":
        raise RuntimeError(f"X8 canonical summary json status is not SUCCESS: {summary_json_path}")
    if int(summary_payload.get("point_count", -1)) != len(expected_points):
        raise RuntimeError(
            "X8 canonical summary json point_count mismatch: "
            f"expected={len(expected_points)} actual={summary_payload.get('point_count')}"
        )
    if int(summary_payload.get("successful_point_count", -1)) != len(expected_points):
        raise RuntimeError(
            "X8 canonical summary json successful_point_count mismatch: "
            f"expected={len(expected_points)} actual={summary_payload.get('successful_point_count')}"
        )
    payload_ws = tuple(int(value) for value in (summary_payload.get("working_set_mib") or []))
    payload_fsync = tuple(int(value) for value in (summary_payload.get("fsync_interval_ops") or []))
    if payload_ws != tuple(X8_EXPECTED_WORKING_SET_MIB):
        raise RuntimeError(
            "X8 canonical summary json working_set_mib mismatch: "
            f"expected={tuple(X8_EXPECTED_WORKING_SET_MIB)} actual={payload_ws}"
        )
    if payload_fsync != tuple(X8_EXPECTED_FSYNC_INTERVAL_OPS):
        raise RuntimeError(
            "X8 canonical summary json fsync_interval_ops mismatch: "
            f"expected={tuple(X8_EXPECTED_FSYNC_INTERVAL_OPS)} actual={payload_fsync}"
        )

    return sorted(
        success_rows,
        key=lambda row: (
            int(str(row.get("working_set_mib") or "0")),
            int(str(row.get("fsync_interval_ops") or "0")),
        ),
    )


def generate_x8_joint_sweep_heatmap(output_dir: pathlib.Path,
                                    sweep_dir: pathlib.Path,
                                    *,
                                    write_auxiliary_figures: bool = True) -> List[str]:
    rows = _load_validated_x8_rows(sweep_dir)

    working_set_values = sorted({int(row["working_set_mib"]) for row in rows})
    fsync_values = sorted({int(row["fsync_interval_ops"]) for row in rows})
    if not working_set_values or not fsync_values:
        return []

    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    data_path = data_dir / "X8_workingset_sync_heatmap.csv"
    write_csv(
        data_path,
        (
            "working_set_mib",
            "total_bytes",
            "fsync_interval_ops",
            "throughput_mib_per_s",
            "sync_wait_seconds",
            "avg_latency_us",
            "p99_us",
            "elapsed_seconds",
            "run_dir",
            "result_csv",
            "aggregate_summary_json",
            "decision_out",
            "manifest_json",
            "source_sweep_dir",
        ),
        [
            (
                row.get("working_set_mib", ""),
                row.get("total_bytes", ""),
                row.get("fsync_interval_ops", ""),
                row.get("throughput_mib_per_s", ""),
                row.get("sync_wait_seconds", ""),
                row.get("avg_latency_us", ""),
                row.get("p99_us", ""),
                row.get("elapsed_seconds", ""),
                relpath(pathlib.Path(str(row.get("run_dir") or "")).resolve()) if str(row.get("run_dir") or "").strip() else "",
                relpath(pathlib.Path(str(row.get("result_csv") or "")).resolve()) if str(row.get("result_csv") or "").strip() else "",
                relpath(pathlib.Path(str(row.get("aggregate_summary_json") or "")).resolve()) if str(row.get("aggregate_summary_json") or "").strip() else "",
                relpath(pathlib.Path(str(row.get("decision_out") or "")).resolve()) if str(row.get("decision_out") or "").strip() else "",
                relpath(pathlib.Path(str(row.get("manifest_json") or "")).resolve()) if str(row.get("manifest_json") or "").strip() else "",
                relpath(sweep_dir),
            )
            for row in rows
        ],
    )
    if not write_auxiliary_figures:
        return []

    metric_values: Dict[Tuple[int, int], Dict[str, float]] = {}
    for row in rows:
        ws = int(row["working_set_mib"])
        fsync = int(row["fsync_interval_ops"])
        metric_values[(ws, fsync)] = {
            "throughput": float(row["throughput_mib_per_s"]),
            "sync_wait": float(row["sync_wait_seconds"]),
        }

    max_throughput = max(value["throughput"] for value in metric_values.values())
    max_sync_wait = max(value["sync_wait"] for value in metric_values.values())
    boundary = classify_x8_boundary_regions(metric_values)

    def metric_color(value: float, max_value: float, palette: str) -> str:
        ratio = 0.0 if max_value <= 0 else min(1.0, value / max_value)
        if palette == "throughput":
            start = (239, 246, 255)
            end = (3, 105, 161)
        else:
            start = (255, 247, 237)
            end = (180, 83, 9)
        rgb = tuple(int(start[idx] + (end[idx] - start[idx]) * ratio) for idx in range(3))
        return f"rgb({rgb[0]},{rgb[1]},{rgb[2]})"

    width = 1500
    height = 700
    margin_l = 194
    margin_t = 118
    panel_gap = 136
    panel_w = 456
    panel_h = 336
    row_label_gap = 16.0
    legend_label_dx = 22.0
    legend_top_baseline_pad = 10.0
    legend_bottom_baseline_pad = 6.0
    cell_w = panel_w / len(fsync_values)
    cell_h = panel_h / len(working_set_values)
    panels = [
        ("吞吐 (MiB/s)", "throughput", max_throughput, 0),
        ("同步等待 (s)", "sync_wait", max_sync_wait, panel_w + panel_gap),
    ]

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(
        lines,
        width,
        "工作集规模 × 同步频率二维热力图",
        subtitle="横轴为同步间隔，纵轴为工作集规模，颜色越深数值越大",
    )

    for panel_title, metric_key, max_value, x_offset in panels:
        panel_x = margin_l + x_offset
        panel_y = margin_t
        lines.append(f'<text x="{panel_x + panel_w/2:.1f}" y="{panel_y - 18:.1f}" text-anchor="middle" font-size="16" font-family="{BODY_FONT_FAMILY}">{panel_title}</text>')
        lines.append(f'<rect x="{panel_x:.1f}" y="{panel_y:.1f}" width="{panel_w:.1f}" height="{panel_h:.1f}" fill="#fffefb" stroke="#e7dccd"/>')
        for row_idx, ws in enumerate(reversed(working_set_values)):
            y = panel_y + row_idx * cell_h
            lines.append(
                f'<text x="{panel_x - row_label_gap:.1f}" y="{y + cell_h/2 + 4:.1f}" '
                f'text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{ws} MiB</text>'
            )
            for col_idx, fsync in enumerate(fsync_values):
                x = panel_x + col_idx * cell_w
                value = metric_values[(ws, fsync)][metric_key]
                fill = metric_color(value, max_value, metric_key)
                lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w:.1f}" height="{cell_h:.1f}" fill="{fill}" stroke="#f5eee7"/>')
                text_color = "#ffffff" if value > max_value * 0.55 else "#111827"
                value_text = f"{value:.1f}" if metric_key == "throughput" else f"{value:.2f}"
                lines.append(f'<text x="{x + cell_w/2:.1f}" y="{y + cell_h/2 + 4:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="{text_color}">{value_text}</text>')
                if metric_key == "throughput":
                    region = boundary.get((ws, fsync), "")
                    if region:
                        stroke = "#111111" if region == "effective" else "#991b1b"
                        dash = "" if region == "effective" else ' stroke-dasharray="6 4"'
                        lines.append(
                            f'<rect x="{x + 5.0:.1f}" y="{y + 5.0:.1f}" width="{cell_w - 10.0:.1f}" height="{cell_h - 10.0:.1f}" '
                            f'fill="none" stroke="{stroke}" stroke-width="2"{dash}/>'
                        )
                        label = "有效区" if region == "effective" else "失效区"
                        label_fill = "#ffffff" if value > max_value * 0.55 else stroke
                        lines.append(
                            f'<text x="{x + cell_w/2:.1f}" y="{y + cell_h - 12.0:.1f}" text-anchor="middle" '
                            f'font-size="10" font-family="{BODY_FONT_FAMILY}" fill="{label_fill}" font-weight="600">{label}</text>'
                        )
        for col_idx, fsync in enumerate(fsync_values):
            x = panel_x + col_idx * cell_w + cell_w / 2.0
            lines.append(f'<text x="{x:.1f}" y="{panel_y + panel_h + 24:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{fsync}</text>')
        lines.append(f'<text x="{panel_x + panel_w/2:.1f}" y="{panel_y + panel_h + 50:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{display_axis_label("fsync_interval_ops")}</text>')

        legend_x = panel_x + panel_w + 28
        legend_y = panel_y + 14
        legend_h = 180
        for idx in range(100):
            ratio = idx / 99.0
            y = legend_y + legend_h - (idx + 1) * (legend_h / 100.0)
            lines.append(
                f'<rect x="{legend_x:.1f}" y="{y:.1f}" width="14" height="{legend_h / 100.0 + 0.6:.1f}" fill="{metric_color(ratio * max_value, max_value, metric_key)}" stroke="none"/>'
            )
        lines.append(f'<rect x="{legend_x:.1f}" y="{legend_y:.1f}" width="14" height="{legend_h:.1f}" fill="none" stroke="#d6cdbf"/>')
        lines.append(
            f'<text x="{legend_x + legend_label_dx:.1f}" y="{legend_y + legend_top_baseline_pad:.1f}" '
            f'font-size="11" font-family="{BODY_FONT_FAMILY}">{max_value:.1f}</text>'
        )
        lines.append(
            f'<text x="{legend_x + legend_label_dx:.1f}" y="{legend_y + legend_h - legend_bottom_baseline_pad:.1f}" '
            f'font-size="11" font-family="{BODY_FONT_FAMILY}">0</text>'
        )

    y_axis_label_x = 54.0
    lines.append(
        f'<text x="{y_axis_label_x:.1f}" y="{margin_t + panel_h/2:.1f}" transform="rotate(-90 {y_axis_label_x:.1f} {margin_t + panel_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{display_axis_label("working_set_mib")}</text>'
    )
    note = f"二维扫描；点位数={len(rows)}；每个点位为重复测量均值。"
    append_wrapped_svg_text(
        lines,
        x=margin_l,
        y=height - 56.0,
        text=note,
        max_width=width - margin_l - 36.0,
        font_size=12.0,
        font_family=BODY_FONT_FAMILY,
        fill="#475569",
    )
    legend_y = height - 86.0
    lines.append(f'<rect x="{margin_l:.1f}" y="{legend_y - 12.0:.1f}" width="24" height="14" fill="none" stroke="#111111" stroke-width="2"/>')
    lines.append(f'<text x="{margin_l + 34.0:.1f}" y="{legend_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">有效: 高吞吐且低同步等待</text>')
    lines.append(f'<rect x="{margin_l + 250.0:.1f}" y="{legend_y - 12.0:.1f}" width="24" height="14" fill="none" stroke="#991b1b" stroke-width="2" stroke-dasharray="6 4"/>')
    lines.append(f'<text x="{margin_l + 284.0:.1f}" y="{legend_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">失效: 低吞吐且高同步等待</text>')
    lines.append("</svg>")

    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/x8_workingset_sync_heatmap.svg",
        "\n".join(lines) + "\n",
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def classify_x8_boundary_regions(metric_values: Mapping[Tuple[int, int], Mapping[str, float]]) -> Dict[Tuple[int, int], str]:
    if not metric_values:
        return {}
    throughputs = [float(value.get("throughput", 0.0)) for value in metric_values.values()]
    waits = [float(value.get("sync_wait", 0.0)) for value in metric_values.values()]
    max_throughput = max(throughputs) if throughputs else 0.0
    max_wait = max(waits) if waits else 0.0
    if max_throughput <= 0.0:
        return {}
    effective_tp = max_throughput * 0.60
    effective_wait = max_wait * 0.25 if max_wait > 0.0 else 0.0
    ineffective_tp = max_throughput * 0.25
    ineffective_wait = max_wait * 0.50 if max_wait > 0.0 else float("inf")
    regions: Dict[Tuple[int, int], str] = {}
    for key, value in metric_values.items():
        throughput = float(value.get("throughput", 0.0))
        wait = float(value.get("sync_wait", 0.0))
        if throughput >= effective_tp and wait <= effective_wait:
            regions[key] = "effective"
        elif throughput <= ineffective_tp and wait >= ineffective_wait:
            regions[key] = "ineffective"
    return regions


def generate_x5_ke6_fault_heatmap(output_dir: pathlib.Path,
                                  ke6_dir: pathlib.Path,
                                  *,
                                  write_auxiliary_figures: bool = True) -> List[str]:
    table_path = output_dir / "tables/T4_ke6_fault_matrix.csv"
    if not table_path.is_file():
        return []
    rows = read_csv_rows(table_path)
    if not rows or not write_auxiliary_figures:
        return []

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    width = 1440
    height = 224 + len(rows) * 48
    margin_l = 260
    margin_t = 126
    cell_w = 150
    cell_h = 34
    cell_font_size = 11.0
    columns = [
        ("fault_stage", "故障阶段"),
        ("actual_result", "实际结果"),
        ("recover_result", "恢复结果"),
        ("final_result", "最终判定"),
        ("contract_ok", "契约符合"),
    ]
    color_map = {
        "runtime": "#dbeafe",
        "recover": "#ede9fe",
        "verify": "#e5e7eb",
        "recover_success_and_restart_ready": "#d1fae5",
        "runtime_fault_observed": "#bfdbfe",
        "recover_fault_observed": "#fde68a",
        "verify_fault_observed": "#e5e7eb",
        "explicit_env_block": "#fed7aa",
        "success": "#d1fae5",
        "expected_fault": "#fef3c7",
        "PASS": "#bbf7d0",
        "FAIL": "#fecaca",
        "NA": "#f3f4f6",
    }

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(lines, width, "KE6 故障矩阵热力图", subtitle="基于 product-scope KE6 实测矩阵摘要")

    for idx, (_, col_label) in enumerate(columns):
        x = margin_l + idx * cell_w
        lines.append(f'<text x="{x + cell_w/2:.1f}" y="{margin_t - 34:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{col_label}</text>')

    for row_idx, row in enumerate(rows):
        y = margin_t + row_idx * 48
        scenario = str(row.get("scenario") or "")
        scenario_lines = wrap_svg_text(scenario, margin_l - 40.0, 12.0)[:2]
        add_multiline_text(
            lines,
            margin_l - 16.0,
            y + cell_h / 2.0 + 2.0,
            "\n".join(scenario_lines),
            font_size=12,
            line_gap=13.0,
            anchor="end",
            fill="#0f172a",
        )
        for col_idx, (field, _) in enumerate(columns):
            value = str(row.get(field) or "")
            x = margin_l + col_idx * cell_w
            fill = color_map.get(value, "#f8fafc")
            lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w - 10:.1f}" height="{cell_h:.1f}" fill="{fill}" stroke="#d8d1c7" rx="6"/>')
            wrapped = wrap_svg_text(display_ke6_label(value), cell_w - 22.0, cell_font_size)[:2]
            line_gap = 11.5
            start_y = y + cell_h / 2.0 - (len(wrapped) - 1) * line_gap / 2.0 + 3.5
            for line_idx, line in enumerate(wrapped):
                lines.append(
                    f'<text x="{x + (cell_w - 10)/2:.1f}" y="{start_y + line_idx * line_gap:.1f}" text-anchor="middle" font-size="{cell_font_size:.0f}" font-family="{BODY_FONT_FAMILY}">{svg_escape(line)}</text>'
                )

    legend_items = [
        ("runtime", "#dbeafe"),
        ("recover", "#ede9fe"),
        ("verify", "#e5e7eb"),
        ("recover_success_and_restart_ready", "#d1fae5"),
        ("recover_fault_observed", "#fde68a"),
        ("runtime_fault_observed", "#bfdbfe"),
        ("explicit_env_block", "#fed7aa"),
        ("PASS", "#bbf7d0"),
    ]
    legend_y = height - 64
    legend_x = margin_l
    legend_cols = 4
    legend_x_gap = 260
    legend_y_gap = 22
    for idx, (label, color) in enumerate(legend_items):
        col = idx % legend_cols
        row = idx // legend_cols
        x = legend_x + col * legend_x_gap
        y = legend_y + row * legend_y_gap
        lines.append(f'<rect x="{x:.1f}" y="{y - 12:.1f}" width="14" height="14" fill="{color}" rx="2"/>')
        lines.append(f'<text x="{x + 20:.1f}" y="{y:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(display_ke6_label(label))}</text>')

    lines.append("</svg>")
    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/x5_ke6_fault_heatmap.svg",
        "\n".join(lines) + "\n",
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def generate_w4_parameter_matrix_figure(output_dir: pathlib.Path, *, write_auxiliary_figures: bool = True) -> List[str]:
    return generate_w4_parameter_matrix_figures(output_dir, write_auxiliary_figures=write_auxiliary_figures)


def ordered_unique_strings(values: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    ordered: List[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def blend_hex_color(start_hex: str, end_hex: str, ratio: float) -> str:
    clamped = max(0.0, min(1.0, ratio))

    def parse_hex(hex_color: str) -> Tuple[int, int, int]:
        normalized = hex_color.lstrip("#")
        return tuple(int(normalized[idx:idx + 2], 16) for idx in (0, 2, 4))  # type: ignore[return-value]

    start_rgb = parse_hex(start_hex)
    end_rgb = parse_hex(end_hex)
    mixed = tuple(
        int(round(start_rgb[idx] + (end_rgb[idx] - start_rgb[idx]) * clamped))
        for idx in range(3)
    )
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def classify_w4_display_state(row: Optional[Dict[str, str]]) -> str:
    if not row:
        return "missing"
    status = str(row.get("status") or "").strip().lower()
    if status in ("", "ok"):
        return "ok"
    backend = str(row.get("backend") or "").strip()
    image_bytes = optional_int(row.get("image_bytes"))
    if backend == "shm_only" and image_bytes is not None and image_bytes >= 1024 * 1024 * 1024:
        return "out_of_scope_ramfs"
    return "failed"


def simplify_w4_case_label(case_label: str, workload: str) -> str:
    prefix = f"{workload} | "
    if case_label.startswith(prefix):
        return case_label[len(prefix):]
    return case_label


def layout_w4_case_label_lines(display_label: str) -> List[str]:
    segments = [segment.strip() for segment in str(display_label).split(" | ") if segment.strip()]
    if not segments:
        return [str(display_label).strip()]
    lines: List[str] = []
    current_segments: List[str] = []
    for segment in segments:
        current_segments.append(segment)
        if len(current_segments) == 2:
            lines.append(" | ".join(current_segments))
            current_segments = []
    if current_segments:
        lines.append(" | ".join(current_segments))
    return lines


def build_w4_case_groups(rows: Sequence[Dict[str, str]]) -> List[Tuple[str, List[str]]]:
    workload_order = ordered_unique_strings(str(row.get("workload") or "").strip() for row in rows)
    groups: List[Tuple[str, List[str]]] = []
    for workload in workload_order:
        case_labels = ordered_unique_strings(
            str(row.get("case_label") or "").strip()
            for row in rows
            if str(row.get("workload") or "").strip() == workload
        )
        if case_labels:
            groups.append((workload, case_labels))
    return groups


def w4_throughput_label(row: Optional[Dict[str, str]]) -> str:
    throughput = optional_float((row or {}).get("throughput_mib_per_s"))
    if throughput is None:
        return "NA"
    return f"{throughput:.1f} MiB/s"


def generate_w4_parameter_matrix_figures(output_dir: pathlib.Path, *, write_auxiliary_figures: bool = True) -> List[str]:
    data_path = output_dir / "data/W4_parameter_matrix.csv"
    if not data_path.is_file():
        return []
    rows = read_csv_rows(data_path)
    if not rows or not write_auxiliary_figures:
        return []

    rows = [row for row in rows if str(row.get("backend") or "") in BACKEND_DISPLAY_NAME]
    if not rows:
        return []

    backend_order = ["native_posix", "shm_only", "tachyon"]
    metrics: Dict[Tuple[str, str], Dict[str, str]] = {}
    for row in rows:
        metrics[(str(row.get("case_label") or ""), str(row.get("backend") or ""))] = row
    case_groups = build_w4_case_groups(rows)
    if not case_groups:
        return []
    case_group_layouts: List[Tuple[str, List[Dict[str, Any]]]] = []
    for workload, case_labels in case_groups:
        group_rows: List[Dict[str, Any]] = []
        for case_label in case_labels:
            display_label = simplify_w4_case_label(case_label, workload)
            label_lines = layout_w4_case_label_lines(display_label)
            row_height = max(52.0, 16.0 + len(label_lines) * 17.0)
            group_rows.append(
                {
                    "case_label": case_label,
                    "display_label": display_label,
                    "label_lines": label_lines,
                    "row_height": row_height,
                }
            )
        case_group_layouts.append((workload, group_rows))

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    workload_title = {"create": "CFITSIO 创建", "update": "CFITSIO 更新"}
    tachyon_rows = [row for row in rows if str(row.get("backend") or "") == "tachyon"]
    throughput_values = [
        optional_float(row.get("throughput_mib_per_s"))
        for row in tachyon_rows
        if classify_w4_display_state(row) == "ok"
    ]
    throughput_values = [value for value in throughput_values if value is not None]
    min_throughput = min(throughput_values) if throughput_values else 0.0
    max_throughput = max(throughput_values) if throughput_values else 1.0
    if math.isclose(min_throughput, max_throughput):
        max_throughput = min_throughput + 1.0

    tachyon_width = 1360
    tachyon_margin_l = 848
    tachyon_margin_t = 104
    tachyon_cell_w = 220
    tachyon_cell_h = 32
    tachyon_panel_gap = 24
    tachyon_row_gap = 10
    tachyon_height = (
        150
        + sum(
            34 + sum(float(entry["row_height"]) + tachyon_row_gap for entry in group_rows)
            for _, group_rows in case_group_layouts
        )
        + (len(case_group_layouts) - 1) * tachyon_panel_gap
        + 64
    )
    tachyon_lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{tachyon_width}" height="{tachyon_height}" viewBox="0 0 {tachyon_width} {tachyon_height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{tachyon_margin_l + tachyon_cell_w/2:.1f}" y="{tachyon_margin_t - 16:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">对象网关</text>',
    ]
    append_svg_title_block(tachyon_lines, tachyon_width, "CFITSIO 参数矩阵：对象网关稳定完成区间")
    current_y = tachyon_margin_t
    for workload, group_rows in case_group_layouts:
        tachyon_lines.append(
            f'<text x="64" y="{current_y + 16:.1f}" font-size="14" font-family="{BODY_FONT_FAMILY}" fill="#334155">{workload_title.get(workload, workload.title())}</text>'
        )
        current_y += 26
        for entry in group_rows:
            case_label = str(entry["case_label"])
            label_lines = list(entry["label_lines"])
            row_height = float(entry["row_height"])
            row_center_y = current_y + row_height / 2.0
            row = metrics.get((case_label, "tachyon"))
            state = classify_w4_display_state(row)
            throughput = optional_float((row or {}).get("throughput_mib_per_s"))
            if state == "ok" and throughput is not None:
                ratio = (throughput - min_throughput) / (max_throughput - min_throughput)
                fill = blend_hex_color("#ecfdf5", "#047857", ratio)
                text_fill = "#0f172a" if ratio < 0.58 else "#f8fafc"
                label = w4_throughput_label(row)
            elif state == "failed":
                fill = "#fecaca"
                text_fill = "#7f1d1d"
                label = "FAIL"
            else:
                fill = "#f8fafc"
                text_fill = "#475569"
                label = "NA"
            add_multiline_text(
                tachyon_lines,
                tachyon_margin_l - 14.0,
                row_center_y + 1.0,
                "\n".join(label_lines),
                font_size=11,
                line_gap=15.5,
                anchor="end",
                fill="#0f172a",
            )
            cell_y = current_y + (row_height - tachyon_cell_h) / 2.0
            tachyon_lines.append(
                f'<rect x="{tachyon_margin_l:.1f}" y="{cell_y:.1f}" width="{tachyon_cell_w - 8:.1f}" height="{tachyon_cell_h:.1f}" fill="{fill}" stroke="#d6cdbf" rx="4"/>'
            )
            tachyon_lines.append(
                f'<text x="{tachyon_margin_l + (tachyon_cell_w - 8)/2:.1f}" y="{cell_y + tachyon_cell_h/2 + 4:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="{text_fill}">{svg_escape(label)}</text>'
            )
            current_y += row_height + tachyon_row_gap
        current_y += tachyon_panel_gap
    tachyon_legend_y = tachyon_height - 42
    tachyon_legend_items = (
        ("较低吞吐", "#ecfdf5"),
        ("较高吞吐", "#047857"),
        ("对象网关真实失败", "#fecaca"),
    )
    for idx, (label, color) in enumerate(tachyon_legend_items):
        x = 48 + idx * 214
        tachyon_lines.append(f'<rect x="{x:.1f}" y="{tachyon_legend_y - 12:.1f}" width="18" height="12" fill="{color}" stroke="#d6cdbf"/>')
        tachyon_lines.append(f'<text x="{x + 26:.1f}" y="{tachyon_legend_y - 2:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{label}</text>')
    tachyon_lines.append("</svg>")
    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/w4_tachyon_matrix.svg",
        "\n".join(tachyon_lines) + "\n",
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )

    compare_width = 1460
    compare_margin_l = 526
    compare_margin_t = 104
    compare_cell_w = 210
    compare_cell_h = 30
    compare_panel_gap = 24
    compare_row_gap = 10
    compare_height = (
        150
        + sum(
            34 + sum(float(entry["row_height"]) + compare_row_gap for entry in group_rows)
            for _, group_rows in case_group_layouts
        )
        + (len(case_group_layouts) - 1) * compare_panel_gap
        + 64
    )
    compare_color_map = {
        "native_posix": "#e2e8f0",
        "shm_only": "#dbeafe",
        "tachyon": "#d1fae5",
        "failed": "#fecaca",
        "out_of_scope_ramfs": "#e5e7eb",
        "missing": "#f8fafc",
    }
    compare_lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{compare_width}" height="{compare_height}" viewBox="0 0 {compare_width} {compare_height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
    ]
    append_svg_title_block(compare_lines, compare_width, "CFITSIO 参数矩阵：不同实现的完成情况与吞吐对照")
    for col_idx, backend in enumerate(backend_order):
        x = compare_margin_l + col_idx * compare_cell_w
        compare_lines.append(
            f'<text x="{x + compare_cell_w/2:.1f}" y="{compare_margin_t - 16:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{display_backend_label(backend)}</text>'
        )
    current_y = compare_margin_t
    for workload, group_rows in case_group_layouts:
        compare_lines.append(
            f'<text x="64" y="{current_y + 16:.1f}" font-size="14" font-family="{BODY_FONT_FAMILY}" fill="#334155">{workload_title.get(workload, workload.title())}</text>'
        )
        current_y += 26
        for entry in group_rows:
            case_label = str(entry["case_label"])
            label_lines = list(entry["label_lines"])
            row_height = float(entry["row_height"])
            row_center_y = current_y + row_height / 2.0
            add_multiline_text(
                compare_lines,
                compare_margin_l - 14.0,
                row_center_y + 1.0,
                "\n".join(label_lines),
                font_size=11,
                line_gap=15.5,
                anchor="end",
                fill="#0f172a",
            )
            for col_idx, backend in enumerate(backend_order):
                x = compare_margin_l + col_idx * compare_cell_w
                row = metrics.get((case_label, backend))
                state = classify_w4_display_state(row)
                fill = compare_color_map.get(state, compare_color_map.get(backend, "#f8fafc")) if state != "ok" else compare_color_map[backend]
                if state == "ok":
                    label = w4_throughput_label(row)
                    text_fill = "#0f172a"
                elif state == "out_of_scope_ramfs":
                    label = "-"
                    text_fill = "#334155"
                elif state == "failed":
                    label = "FAIL"
                    text_fill = "#7f1d1d"
                else:
                    label = "NA"
                    text_fill = "#475569"
                cell_y = current_y + (row_height - compare_cell_h) / 2.0
                compare_lines.append(
                    f'<rect x="{x:.1f}" y="{cell_y:.1f}" width="{compare_cell_w - 8:.1f}" height="{compare_cell_h:.1f}" fill="{fill}" stroke="#d6cdbf" rx="4"/>'
                )
                compare_lines.append(
                    f'<text x="{x + (compare_cell_w - 8)/2:.1f}" y="{cell_y + compare_cell_h/2 + 4:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="{text_fill}">{svg_escape(label)}</text>'
                )
            current_y += row_height + compare_row_gap
        current_y += compare_panel_gap
    compare_legend_y = compare_height - 42
    compare_legend_items = (
        ("正常完成", "#d1fae5"),
        ("前台页池越界", "#e5e7eb"),
        ("真实失败", "#fecaca"),
    )
    for idx, (label, color) in enumerate(compare_legend_items):
        x = 48 + idx * 214
        compare_lines.append(f'<rect x="{x:.1f}" y="{compare_legend_y - 12:.1f}" width="18" height="12" fill="{color}" stroke="#d6cdbf"/>')
        compare_lines.append(f'<text x="{x + 26:.1f}" y="{compare_legend_y - 2:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{label}</text>')
    compare_lines.append("</svg>")
    compare_text = "\n".join(compare_lines) + "\n"
    write_paper_figure(
        output_dir,
        "figures/w4_backend_comparison_matrix.svg",
        compare_text,
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    write_paper_figure(
        output_dir,
        "figures/w4_parameter_matrix.svg",
        compare_text,
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def collect_f5_stage_length_rows(stage_runs: Sequence[Tuple[str, pathlib.Path]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for duration_label, run_dir in stage_runs:
        summary_path = run_dir / "summary.json"
        matrix_path = run_dir / "matrix_summary.tsv"
        if not summary_path.is_file() or not matrix_path.is_file():
            continue
        summary = load_json(summary_path)
        if str(summary.get("final_status") or "").upper() != "SUCCESS":
            continue
        if str(summary.get("decision") or "").upper() != "PASS":
            continue

        matrix_rows = read_tsv_rows(matrix_path)
        if not matrix_rows:
            continue
        row = matrix_rows[0]
        target_sec = optional_float(first_non_empty(row.get("target_sec"), row.get("bench_duration_sec")))
        io_size_bytes = optional_float(row.get("io_size_bytes"))
        total_ops = sum(
            optional_int(row.get(field)) or 0
            for field in (
                "bench_seq_read_ops_total",
                "bench_rand_read_ops_total",
                "bench_hot_write_ops_total",
                "bench_cold_write_ops_total",
            )
        )
        derived_throughput_mib_per_s = None
        if target_sec not in (None, 0.0) and io_size_bytes not in (None, 0.0) and total_ops > 0:
            derived_throughput_mib_per_s = (
                (float(total_ops) * float(io_size_bytes)) / (1024.0 * 1024.0 * float(target_sec))
            )

        tail_path = resolve_artifact_path(row.get("tail_latency_timeseries"), base_dir=run_dir)
        tail_rows = read_csv_rows(tail_path) if tail_path.is_file() else []
        tail_last = tail_rows[-1] if tail_rows else {}
        read_p99_us = optional_float(tail_last.get("read_p99_us"))

        rows.append(
            {
                "duration_label": duration_label,
                "duration_minutes": None if target_sec is None else float(target_sec) / 60.0,
                "duration_seconds": target_sec,
                "run_id": str(summary.get("run_id") or run_dir.name),
                "decision": str(summary.get("decision") or ""),
                "final_status": str(summary.get("final_status") or ""),
                "profile": str(row.get("profile") or ""),
                "derived_throughput_mib_per_s": derived_throughput_mib_per_s,
                "read_p99_us": read_p99_us,
                "tail_latency_timeseries": relpath(tail_path),
                "matrix_summary_tsv": relpath(matrix_path),
                "summary_json": relpath(summary_path),
                "run_dir": relpath(run_dir),
            }
        )
    rows.sort(key=lambda item: (item["duration_seconds"] or 0.0, item["duration_label"]))
    return rows


def collect_f5_sync_frequency_rows(sync_runs: Sequence[Tuple[str, int, pathlib.Path]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for label, fsync_interval_ops, run_dir in sync_runs:
        result_csv = run_dir / "results.csv"
        aggregate_path = run_dir / "aggregate_summary.json"
        decision_path = run_dir / "decision.out"
        manifest_path = run_dir / "manifest.json"
        if not result_csv.is_file() or not aggregate_path.is_file() or not decision_path.is_file() or not manifest_path.is_file():
            continue
        derived_rows = [
            row
            for row in build_thesis_derived_rows(run_dir)
            if row.get("backend") == "tachyon" and row.get("workload") == "sequential" and row.get("status") == "ok"
        ]
        summary = summarize_t5_run_rows(derived_rows).get("sequential")
        if not summary:
            continue
        rows.append(
            {
                "label": label,
                "fsync_interval_ops": fsync_interval_ops,
                "throughput_mib_per_s": summary.get("throughput_mib_per_s"),
                "elapsed_seconds": summary.get("elapsed_seconds"),
                "avg_latency_us": summary.get("avg_latency_us"),
                "p95_us": summary.get("p95_us"),
                "p99_us": summary.get("p99_us"),
                "sync_wait_seconds": summary.get("sync_wait_seconds"),
                "run_dir": relpath(run_dir),
                "result_csv": relpath(result_csv),
                "aggregate_summary_json": relpath(aggregate_path),
                "decision_out": relpath(decision_path),
                "manifest_json": relpath(manifest_path),
            }
        )
    rows.sort(key=lambda item: (item["fsync_interval_ops"], item["label"]))
    return rows


def collect_f5_backend_fluctuation_rows(fluctuation_dir: pathlib.Path) -> List[Dict[str, Any]]:
    summary_path = fluctuation_dir / "sweep_summary.csv"
    decision_path = fluctuation_dir / "decision.out"
    manifest_path = fluctuation_dir / "manifest.json"
    if not summary_path.is_file() or not decision_path.is_file() or not manifest_path.is_file():
        return []
    if read_env_key(decision_path, "F5_BACKEND_FLUCTUATION_STATUS") != "SUCCESS":
        return []

    rows: List[Dict[str, Any]] = []
    for row in read_csv_rows(summary_path):
        if str(row.get("suite_status") or "").upper() != "SUCCESS":
            continue
        rows.append(
            {
                "label": str(row.get("label") or ""),
                "delay_ms": optional_float(row.get("delay_ms")),
                "jitter_ms": optional_float(row.get("jitter_ms")),
                "throughput_mib_per_s": optional_float(row.get("throughput_mib_per_s")),
                "elapsed_seconds": optional_float(row.get("elapsed_seconds")),
                "avg_latency_us": optional_float(row.get("avg_latency_us")),
                "p95_us": optional_float(row.get("p95_us")),
                "p99_us": optional_float(row.get("p99_us")),
                "sync_wait_seconds": optional_float(row.get("sync_wait_seconds")),
                "suite_status": str(row.get("suite_status") or ""),
                "failed_cases": str(row.get("failed_cases") or ""),
                "run_dir": relpath(pathlib.Path(str(row.get("run_dir") or ""))),
                "result_csv": relpath(pathlib.Path(str(row.get("result_csv") or ""))),
                "aggregate_summary_json": relpath(pathlib.Path(str(row.get("aggregate_summary_json") or ""))),
                "decision_out": relpath(pathlib.Path(str(row.get("decision_out") or ""))),
                "manifest_json": relpath(pathlib.Path(str(row.get("manifest_json") or ""))),
                "runner_stdout": relpath(pathlib.Path(str(row.get("runner_stdout") or ""))),
                "runner_stderr": relpath(pathlib.Path(str(row.get("runner_stderr") or ""))),
            }
        )
    rows.sort(key=lambda item: ((item["delay_ms"] or 0.0), (item["jitter_ms"] or 0.0), item["label"]))
    return rows


def format_backend_fluctuation_point_label(delay_ms: Any, jitter_ms: Any, sample_index: Any) -> str:
    delay = optional_float(delay_ms) or 0.0
    jitter = optional_float(jitter_ms) or 0.0
    sample = optional_int(sample_index) or 0
    delay_text = f"{delay:g}ms"
    if jitter:
        delay_text = f"{delay_text}±{jitter:g}ms"
    return f"{delay_text} #{sample}"


def format_backend_fluctuation_group_label(delay_ms: Any, jitter_ms: Any) -> str:
    delay = optional_float(delay_ms) or 0.0
    jitter = optional_float(jitter_ms) or 0.0
    label = f"{delay:g}ms"
    if jitter:
        label = f"{label}±{jitter:g}ms"
    return label


def collect_f5_backend_fluctuation_sample_rows(fluctuation_dir: pathlib.Path) -> List[Dict[str, Any]]:
    palette = ["#0f766e", "#1d4ed8", "#b45309", "#7c3aed", "#dc2626", "#475569"]
    sample_rows: List[Dict[str, Any]] = []
    group_rows = collect_f5_backend_fluctuation_rows(fluctuation_dir)
    for index, group in enumerate(group_rows):
        result_csv = REPO_ROOT / str(group["result_csv"])
        if not result_csv.is_file():
            continue
        color = palette[index % len(palette)]
        for row in read_csv_rows(result_csv):
            if str(row.get("backend") or "").strip() != "tachyon":
                continue
            if str(row.get("sample_kind") or "").strip() != "measured":
                continue
            if str(row.get("status") or "").strip() != "ok":
                continue
            queue_depth_peak = optional_float(row.get("mpu_queue_depth_peak"))
            queue_depth_sum = optional_float(row.get("mpu_queue_depth_sum"))
            queue_depth_samples = optional_float(row.get("mpu_queue_depth_samples"))
            barrier_seconds = optional_float(row.get("barrier_seconds"))
            throughput = optional_float(row.get("throughput_mib_per_s"))
            file_pending_remote_commit_pages = first_non_none_float(
                row.get("file_pending_remote_commit_pages"),
                row.get("file_dirty_pages"),
                row.get("dirty_pages"),
            )
            pool_total_pages = optional_float(row.get("pool_total_pages"))
            dirty_ratio = None
            if file_pending_remote_commit_pages is not None and pool_total_pages not in (None, 0.0):
                dirty_ratio = file_pending_remote_commit_pages / pool_total_pages
            queue_depth_mean = None
            if queue_depth_sum is not None and queue_depth_samples not in (None, 0.0):
                queue_depth_mean = queue_depth_sum / queue_depth_samples
            sample_rows.append(
                {
                    "label": group["label"],
                    "delay_ms": group["delay_ms"],
                    "jitter_ms": group["jitter_ms"],
                    "sample_index": optional_int(row.get("sample_index")),
                    "sample_sequence": optional_int(row.get("sample_sequence")),
                    "temperature_label": str(row.get("temperature_label") or ""),
                    "queue_depth_peak": queue_depth_peak,
                    "queue_depth_mean": queue_depth_mean,
                    "sync_wait_seconds": barrier_seconds,
                    "throughput_mib_per_s": throughput,
                    "dirty_pages": file_pending_remote_commit_pages,
                    "pool_total_pages": pool_total_pages,
                    "dirty_ratio": dirty_ratio,
                    "point_label": format_backend_fluctuation_point_label(
                        group["delay_ms"],
                        group["jitter_ms"],
                        row.get("sample_index"),
                    ),
                    "color": color,
                    "result_csv": relpath(result_csv),
                }
            )
    sample_rows.sort(
        key=lambda item: (
            item["delay_ms"] if item["delay_ms"] is not None else -1.0,
            item["sample_sequence"] if item["sample_sequence"] is not None else 999999,
            item["point_label"],
        )
    )
    return sample_rows


def aggregate_backend_fluctuation_sample_points(rows: Sequence[Dict[str, Any]],
                                                *,
                                                x_key: str,
                                                y_key: str) -> List[Dict[str, Any]]:
    grouped: Dict[Tuple[float, float], List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        x_value = optional_float(row.get(x_key))
        y_value = optional_float(row.get(y_key))
        delay = optional_float(row.get("delay_ms"))
        jitter = optional_float(row.get("jitter_ms")) or 0.0
        if x_value is None or y_value is None or delay is None:
            continue
        grouped[(delay, jitter)].append(row)

    points: List[Dict[str, Any]] = []
    for (delay, jitter), group_rows in sorted(grouped.items()):
        x_values = [float(row[x_key]) for row in group_rows if optional_float(row.get(x_key)) is not None]
        y_values = [float(row[y_key]) for row in group_rows if optional_float(row.get(y_key)) is not None]
        if not x_values or not y_values:
            continue
        color = str(group_rows[0].get("color") or "#111827")
        points.append(
            {
                "delay_ms": delay,
                "jitter_ms": jitter,
                "sample_count": len(group_rows),
                x_key: fmean(x_values),
                y_key: fmean(y_values),
                "point_label": format_backend_fluctuation_group_label(delay, jitter),
                "color": color,
            }
        )
    return points


def write_f5_stage_length_summary(output_dir: pathlib.Path,
                                  stage_runs: Sequence[Tuple[str, pathlib.Path]]) -> Optional[pathlib.Path]:
    rows = collect_f5_stage_length_rows(stage_runs)
    path = output_dir / "data/F5_stage_length_summary.csv"
    if not rows:
        remove_outputs(output_dir, ("data/F5_stage_length_summary.csv",))
        return None
    write_csv(
        path,
        (
            "duration_label",
            "duration_minutes",
            "duration_seconds",
            "run_id",
            "decision",
            "final_status",
            "profile",
            "derived_throughput_mib_per_s",
            "read_p99_us",
            "run_dir",
            "summary_json",
            "matrix_summary_tsv",
            "tail_latency_timeseries",
        ),
        [
            (
                row["duration_label"],
                format_num(row["duration_minutes"], 3),
                format_num(row["duration_seconds"], 3),
                row["run_id"],
                row["decision"],
                row["final_status"],
                row["profile"],
                format_num(row["derived_throughput_mib_per_s"], 6),
                format_num(row["read_p99_us"], 6),
                row["run_dir"],
                row["summary_json"],
                row["matrix_summary_tsv"],
                row["tail_latency_timeseries"],
            )
            for row in rows
        ],
    )
    return path


def write_f5_sync_frequency_summary(output_dir: pathlib.Path,
                                    sync_runs: Sequence[Tuple[str, int, pathlib.Path]]) -> Optional[pathlib.Path]:
    rows = collect_f5_sync_frequency_rows(sync_runs)
    path = output_dir / "data/F5_sync_frequency_summary.csv"
    if not rows:
        remove_outputs(output_dir, ("data/F5_sync_frequency_summary.csv",))
        return None
    write_csv(
        path,
        (
            "label",
            "fsync_interval_ops",
            "throughput_mib_per_s",
            "elapsed_seconds",
            "avg_latency_us",
            "p95_us",
            "p99_us",
            "sync_wait_seconds",
            "run_dir",
            "result_csv",
            "aggregate_summary_json",
            "decision_out",
            "manifest_json",
        ),
        [
            (
                row["label"],
                row["fsync_interval_ops"],
                format_num(row["throughput_mib_per_s"], 6),
                format_num(row["elapsed_seconds"], 6),
                format_num(row["avg_latency_us"], 6),
                format_num(row["p95_us"], 6),
                format_num(row["p99_us"], 6),
                format_num(row["sync_wait_seconds"], 6),
                row["run_dir"],
                row["result_csv"],
                row["aggregate_summary_json"],
                row["decision_out"],
                row["manifest_json"],
            )
            for row in rows
        ],
    )
    return path


def write_f5_backend_fluctuation_summary(output_dir: pathlib.Path,
                                         fluctuation_dir: pathlib.Path) -> Optional[pathlib.Path]:
    rows = collect_f5_backend_fluctuation_rows(fluctuation_dir)
    path = output_dir / "data/F5_backend_fluctuation_summary.csv"
    if not rows:
        remove_outputs(output_dir, ("data/F5_backend_fluctuation_summary.csv",))
        return None
    write_csv(
        path,
        (
            "label",
            "delay_ms",
            "jitter_ms",
            "throughput_mib_per_s",
            "elapsed_seconds",
            "avg_latency_us",
            "p95_us",
            "p99_us",
            "sync_wait_seconds",
            "suite_status",
            "failed_cases",
            "run_dir",
            "result_csv",
            "aggregate_summary_json",
            "decision_out",
            "manifest_json",
            "runner_stdout",
            "runner_stderr",
        ),
        [
            (
                row["label"],
                format_num(row["delay_ms"], 3),
                format_num(row["jitter_ms"], 3),
                format_num(row["throughput_mib_per_s"], 6),
                format_num(row["elapsed_seconds"], 6),
                format_num(row["avg_latency_us"], 6),
                format_num(row["p95_us"], 6),
                format_num(row["p99_us"], 6),
                format_num(row["sync_wait_seconds"], 6),
                row["suite_status"],
                row["failed_cases"],
                row["run_dir"],
                row["result_csv"],
                row["aggregate_summary_json"],
                row["decision_out"],
                row["manifest_json"],
                row["runner_stdout"],
                row["runner_stderr"],
            )
            for row in rows
        ],
    )
    return path


def generate_f5_figures(output_dir: pathlib.Path,
                        sweep_dir: pathlib.Path,
                        stage_runs: Sequence[Tuple[str, pathlib.Path]],
                        *,
                        write_auxiliary_figures: bool = True) -> List[str]:
    if not write_auxiliary_figures:
        return []
    rows = read_tsv_rows(sweep_dir / "sweep_summary.tsv")
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    grouped: Dict[str, List[Tuple[float, float]]] = {"auto": [], "off": []}
    grouped_p99: Dict[str, List[Tuple[float, float]]] = {"auto": [], "off": []}
    for row in rows:
        mode = row["bp_mode"]
        try:
            alpha = float(row["alpha_pct"])
            tp = float(row["throughput_mib_per_s"])
            p99 = float(row["read_p99_us"])
        except ValueError:
            continue
        grouped.setdefault(mode, []).append((alpha, tp))
        grouped_p99.setdefault(mode, []).append((alpha, p99))
    for values in grouped.values():
        values.sort()
    for values in grouped_p99.values():
        values.sort()

    throughput_svg = svg_line_chart("Working-Set 对吞吐的影响", grouped, "MiB/s", "alpha_pct")
    written: List[str] = []
    write_paper_figure(
        output_dir,
        "figures/f5_workingset_throughput.svg",
        throughput_svg,
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    p99_svg = svg_line_chart("Working-Set 对 read p99 的影响", grouped_p99, "us", "alpha_pct")
    write_paper_figure(
        output_dir,
        "figures/f5_workingset_read_p99.svg",
        p99_svg,
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )

    stage_rows = collect_f5_stage_length_rows(stage_runs)
    if stage_rows:
        stage_throughput = {
            "lt2": [
                (float(row["duration_minutes"]), float(row["derived_throughput_mib_per_s"]))
                for row in stage_rows
                if row["duration_minutes"] is not None and row["derived_throughput_mib_per_s"] is not None
            ]
        }
        stage_read_p99 = {
            "lt2": [
                (float(row["duration_minutes"]), float(row["read_p99_us"]))
                for row in stage_rows
                if row["duration_minutes"] is not None and row["read_p99_us"] is not None
            ]
        }
        stage_tp_svg = svg_line_chart(
            "LT2 阶段长度对派生吞吐的影响",
            stage_throughput,
            "MiB/s",
            "stage_length_minutes",
            {"lt2": "#1d4ed8"},
        )
        write_paper_figure(
            output_dir,
            "figures/f5_stage_length_throughput.svg",
            stage_tp_svg,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )

        stage_p99_svg = svg_line_chart(
            "LT2 阶段长度对 read p99 的影响",
            stage_read_p99,
            "us",
            "stage_length_minutes",
            {"lt2": "#1d4ed8"},
        )
        write_paper_figure(
            output_dir,
            "figures/f5_stage_length_read_p99.svg",
            stage_p99_svg,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )

    return written


def generate_f5_sync_frequency_figures(output_dir: pathlib.Path,
                                       sync_runs: Sequence[Tuple[str, int, pathlib.Path]],
                                       *,
                                       write_auxiliary_figures: bool = True) -> List[str]:
    if not write_auxiliary_figures:
        return []
    rows = collect_f5_sync_frequency_rows(sync_runs)
    if not rows:
        return []
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    throughput_series = {
        "gateway": [
            (float(row["fsync_interval_ops"]), float(row["throughput_mib_per_s"]))
            for row in rows
            if row["throughput_mib_per_s"] is not None
        ]
    }
    sync_wait_series = {
        "gateway": [
            (float(row["fsync_interval_ops"]), float(row["sync_wait_seconds"]))
            for row in rows
            if row["sync_wait_seconds"] is not None
        ]
    }
    written: List[str] = []
    throughput_svg = svg_line_chart(
        "同步频率对吞吐的影响",
        throughput_series,
        "MiB/s",
        "fsync_interval_ops",
        {"gateway": "#7c3aed"},
    )
    write_paper_figure(
        output_dir,
        "figures/f5_sync_frequency_throughput.svg",
        throughput_svg,
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )

    sync_wait_svg = svg_line_chart(
        "同步频率对同步等待的影响",
        sync_wait_series,
        "seconds",
        "fsync_interval_ops",
        {"gateway": "#c2410c"},
    )
    write_paper_figure(
        output_dir,
        "figures/f5_sync_frequency_sync_wait.svg",
        sync_wait_svg,
        written,
        write_auxiliary_figures=write_auxiliary_figures,
    )
    return written


def generate_f5_backend_fluctuation_figures(output_dir: pathlib.Path,
                                            fluctuation_dir: pathlib.Path,
                                            *,
                                            write_auxiliary_figures: bool = True) -> List[str]:
    rows = collect_f5_backend_fluctuation_rows(fluctuation_dir)
    if not rows:
        return []
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    throughput_series = {
        "gateway": [
            (float(row["delay_ms"]), float(row["throughput_mib_per_s"]))
            for row in rows
            if row["delay_ms"] is not None and row["throughput_mib_per_s"] is not None
        ]
    }
    sync_wait_series = {
        "gateway": [
            (float(row["delay_ms"]), float(row["sync_wait_seconds"]))
            for row in rows
            if row["delay_ms"] is not None and row["sync_wait_seconds"] is not None
        ]
    }
    written: List[str] = []
    if write_auxiliary_figures:
        throughput_svg = svg_line_chart(
            "后端波动对吞吐的影响",
            throughput_series,
            "MiB/s",
            "delay_ms",
            {"gateway": "#0f766e"},
        )
        write_paper_figure(
            output_dir,
            "figures/f5_backend_fluctuation_throughput.svg",
            throughput_svg,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )

        sync_wait_svg = svg_line_chart(
            "后端波动对同步等待的影响",
            sync_wait_series,
            "seconds",
            "delay_ms",
            {"gateway": "#c2410c"},
        )
        write_paper_figure(
            output_dir,
            "figures/f5_backend_fluctuation_sync_wait.svg",
            sync_wait_svg,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )

        x9_svg = svg_line_chart(
            "后端波动与同步等待",
            sync_wait_series,
            "seconds",
            "delay_ms",
            {"gateway": "#c2410c"},
        )
        write_paper_figure(
            output_dir,
            "figures/x9_backend_fluctuation_sync_wait.svg",
            x9_svg,
            written,
            write_auxiliary_figures=write_auxiliary_figures,
        )

    sample_rows = collect_f5_backend_fluctuation_sample_rows(fluctuation_dir)
    if sample_rows:
        data_dir = output_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        x6_data_path = data_dir / "X6_queue_depth_sync_wait_correlation.csv"
        write_csv(
            x6_data_path,
            (
                "label",
                "delay_ms",
                "jitter_ms",
                "sample_index",
                "sample_sequence",
                "temperature_label",
                "queue_depth_peak",
                "queue_depth_mean",
                "sync_wait_seconds",
                "point_label",
                "result_csv",
            ),
            [
                (
                    row["label"],
                    format_num(row["delay_ms"], 3),
                    format_num(row["jitter_ms"], 3),
                    row["sample_index"],
                    row["sample_sequence"],
                    row["temperature_label"],
                    format_num(row["queue_depth_peak"], 6),
                    format_num(row["queue_depth_mean"], 6),
                    format_num(row["sync_wait_seconds"], 6),
                    row["point_label"],
                    row["result_csv"],
                )
                for row in sample_rows
            ],
        )
        if write_auxiliary_figures:
            x6_points = aggregate_backend_fluctuation_sample_points(
                sample_rows,
                x_key="queue_depth_peak",
                y_key="sync_wait_seconds",
            )
            x6_svg = svg_scatter_chart(
                "队列深度峰值与同步等待",
                x6_points,
                x_key="queue_depth_peak",
                y_key="sync_wait_seconds",
                x_label="队列深度峰值",
                y_label="同步等待 / barrier 时间 (s)",
            )
            if x6_svg:
                write_paper_figure(
                    output_dir,
                    "figures/x6_queue_depth_sync_wait_correlation.svg",
                    x6_svg,
                    written,
                    write_auxiliary_figures=write_auxiliary_figures,
                )

        x7_data_path = data_dir / "X7_dirty_ratio_throughput_correlation.csv"
        write_csv(
            x7_data_path,
            (
                "label",
                "delay_ms",
                "jitter_ms",
                "sample_index",
                "sample_sequence",
                "temperature_label",
                "dirty_pages",
                "pool_total_pages",
                "dirty_ratio",
                "throughput_mib_per_s",
                "point_label",
                "result_csv",
            ),
            [
                (
                    row["label"],
                    format_num(row["delay_ms"], 3),
                    format_num(row["jitter_ms"], 3),
                    row["sample_index"],
                    row["sample_sequence"],
                    row["temperature_label"],
                    format_num(row["dirty_pages"], 6),
                    format_num(row["pool_total_pages"], 6),
                    format_num(row["dirty_ratio"], 6),
                    format_num(row["throughput_mib_per_s"], 6),
                    row["point_label"],
                    row["result_csv"],
                )
                for row in sample_rows
            ],
        )
        if write_auxiliary_figures:
            x7_points = aggregate_backend_fluctuation_sample_points(
                sample_rows,
                x_key="dirty_ratio",
                y_key="throughput_mib_per_s",
            )
            x7_svg = svg_scatter_chart(
                "脏页占比与吞吐",
                x7_points,
                x_key="dirty_ratio",
                y_key="throughput_mib_per_s",
                x_label="脏页占比",
                y_label="吞吐 (MiB/s)",
            )
            if x7_svg:
                write_paper_figure(
                    output_dir,
                    "figures/x7_dirty_ratio_throughput_correlation.svg",
                    x7_svg,
                    written,
                    write_auxiliary_figures=write_auxiliary_figures,
                )
            else:
                remove_outputs(output_dir, ("figures/x7_dirty_ratio_throughput_correlation.svg",))
    return written


def build_f5_index(output_dir: pathlib.Path,
                   sweep_dir: pathlib.Path,
                   stage_runs: Sequence[Tuple[str, pathlib.Path]],
                   stage_summary_csv: Optional[pathlib.Path],
                   fluctuation_dir: pathlib.Path,
                   fluctuation_summary_csv: Optional[pathlib.Path],
                   sync_summary_csv: Optional[pathlib.Path],
                    sync_runs: Sequence[Tuple[str, int, pathlib.Path]]) -> List[Tuple[str, str]]:
    rows = [
        ("working_set_sweep_summary_tsv", relpath(sweep_dir / "sweep_summary.tsv")),
        ("working_set_sweep_summary_json", relpath(sweep_dir / "sweep_summary.json")),
    ]
    if stage_summary_csv is not None and stage_summary_csv.is_file():
        rows.append(("stage_length_summary_csv", bundle_relpath(output_dir, stage_summary_csv)))
    if fluctuation_summary_csv is not None and fluctuation_summary_csv.is_file():
        rows.extend(
            [
                ("backend_fluctuation_decision_out", relpath(fluctuation_dir / "decision.out")),
                ("backend_fluctuation_manifest_json", relpath(fluctuation_dir / "manifest.json")),
                ("backend_fluctuation_summary_csv", bundle_relpath(output_dir, fluctuation_summary_csv)),
                ("backend_fluctuation_summary_json", relpath(fluctuation_dir / "sweep_summary.json")),
            ]
        )
    if sync_summary_csv is not None and sync_summary_csv.is_file():
        rows.append(("sync_frequency_summary_csv", bundle_relpath(output_dir, sync_summary_csv)))
    for duration_label, run_dir in stage_runs:
        if (run_dir / "summary.json").is_file():
            rows.append((f"stage_length_{duration_label}_summary_json", relpath(run_dir / "summary.json")))
        if (run_dir / "matrix_summary.tsv").is_file():
            rows.append((f"stage_length_{duration_label}_matrix_summary_tsv", relpath(run_dir / "matrix_summary.tsv")))
    for row in collect_f5_backend_fluctuation_rows(fluctuation_dir):
        label = str(row["label"])
        rows.append((f"backend_fluctuation_{label}_result_csv", row["result_csv"]))
        rows.append((f"backend_fluctuation_{label}_aggregate_summary_json", row["aggregate_summary_json"]))
        rows.append((f"backend_fluctuation_{label}_runner_stdout", row["runner_stdout"]))
        rows.append((f"backend_fluctuation_{label}_runner_stderr", row["runner_stderr"]))
    for label, fsync_interval_ops, run_dir in sync_runs:
        if (run_dir / "decision.out").is_file():
            rows.append((f"sync_frequency_{label}_decision_out", relpath(run_dir / "decision.out")))
        if (run_dir / "results.csv").is_file():
            rows.append((f"sync_frequency_{label}_results_csv", relpath(run_dir / "results.csv")))
        if (run_dir / "aggregate_summary.json").is_file():
            rows.append((f"sync_frequency_{label}_aggregate_summary_json", relpath(run_dir / "aggregate_summary.json")))
    write_csv(output_dir / "indexes/f5_index.csv", ("artifact", "path"), rows)
    return rows


def _run_build_metadata(run_dir: pathlib.Path) -> Tuple[str, str]:
    for filename in ("env_summary.json", "manifest.json", "fit_summary.json"):
        payload = safe_load_json(run_dir / filename)
        if not payload:
            continue
        build_type = str(payload.get("bench_build_type") or payload.get("build_type") or "")
        bench_entry = str(payload.get("bench_entry") or payload.get("bench_bin") or "")
        return build_type, bench_entry
    return "", ""


def _paper_source_status(build_type: str) -> str:
    return "ok" if not benchmark_provenance.paper_build_type_reason(build_type) else "unoptimized_or_unknown_build"


def paper_figure_source_provenance_rows(
    *,
    thesis_dir: pathlib.Path = DEFAULT_THESIS_DIR,
    completion_evidence_dir: pathlib.Path = DEFAULT_COMPLETION_EVIDENCE_DIR,
    x8_dir: pathlib.Path = DEFAULT_X8_JOINT_SWEEP_DIR,
    api_k_dir: Optional[pathlib.Path] = None,
) -> List[Tuple[str, str, str, str, str]]:
    rows: List[Tuple[str, str, str, str, str]] = []
    thesis_build_type, thesis_bench = _run_build_metadata(thesis_dir)
    rows.append(("figures/f4_thesis_elapsed.svg", relpath(thesis_dir), thesis_bench, thesis_build_type, _paper_source_status(thesis_build_type)))
    completion_build_type, completion_bench = _run_build_metadata(completion_evidence_dir)
    rows.append(("figures/f4_residual_breakdown.svg", relpath(completion_evidence_dir), completion_bench, completion_build_type, _paper_source_status(completion_build_type)))
    if api_k_dir is None:
        api_runs = discover_api_k_vector_runs()
        api_k_dir = api_runs[0] if api_runs else None
    if api_k_dir is not None:
        api_build_type, api_bench = _run_build_metadata(api_k_dir)
        rows.append(("figures/f4_api_k_vector.svg", relpath(api_k_dir), api_bench, api_build_type, _paper_source_status(api_build_type)))
    x8_manifests = sorted((x8_dir / "runs").glob("*/manifest.json"))
    if x8_manifests:
        build_types = []
        benches = []
        for manifest_path in x8_manifests:
            build_type, bench = _run_build_metadata(manifest_path.parent)
            build_types.append(build_type)
            if bench:
                benches.append(bench)
        build_type_label = ";".join(sorted(set(build_types)))
        status = "ok" if build_types and all(not benchmark_provenance.paper_build_type_reason(item) for item in build_types) else "unoptimized_or_unknown_build"
        rows.append(("figures/f6_boundary_decoupling.svg", relpath(x8_dir), ";".join(sorted(set(benches))), build_type_label, status))
    else:
        x8_build_type, x8_bench = _run_build_metadata(x8_dir)
        rows.append(("figures/f6_boundary_decoupling.svg", relpath(x8_dir), x8_bench, x8_build_type, _paper_source_status(x8_build_type)))
    return rows


def build_data_indexes(output_dir: pathlib.Path,
                       thesis_dir: pathlib.Path,
                       completion_evidence_dir: pathlib.Path,
                       realworld_dir: pathlib.Path,
                       w4_dir: pathlib.Path,
                       recovery_dir: Optional[pathlib.Path],
                       ke6_dir: Optional[pathlib.Path],
                       fluctuation_dir: pathlib.Path,
                       t5_metadata: Dict[str, Any],
                       runtime_context: Optional[Dict[str, Any]] = None) -> None:
    w4_parameter_matrix_exists = (output_dir / "data/W4_parameter_matrix.csv").is_file()
    t5_completed = bool(t5_metadata.get("completed"))
    completed_t5_group_paths = t5_metadata.get("group_paths") or {}
    lt2_dir_exists = DEFAULT_LT2_DIR.is_dir()
    stage_length_available = bool(collect_f5_stage_length_rows(DEFAULT_F5_STAGE_LENGTH_RUNS))
    f15_exists = (output_dir / "data/F15_frontend_resource_evolution.csv").is_file()
    f16_exists = (output_dir / "data/F16_backend_writeback_evolution.csv").is_file()
    t4_fault_reliability_exists = (output_dir / "data/T4_fault_reliability_summary.csv").is_file()
    rows = [
        ("thesis_results_csv", relpath(thesis_dir / "results.csv")),
        ("thesis_aggregate_summary", relpath(thesis_dir / "aggregate_summary.json")),
        ("thesis_logs_dir", relpath(thesis_dir / "logs")),
        ("realworld_results_csv", relpath(realworld_dir / "results.csv")),
        ("realworld_aggregate_summary", relpath(realworld_dir / "aggregate_summary.json")),
        ("realworld_logs_dir", relpath(realworld_dir / "logs")),
        ("w4_protocol_summary", relpath(w4_dir / "protocol_summary.json")),
        ("w4_suite_runs_dir", relpath(w4_dir / "suite_runs/w4")),
        ("w4_event_logs_dir", relpath(w4_dir / "suite_runs/w4")),
        ("x8_joint_sweep_dir", relpath(DEFAULT_X8_JOINT_SWEEP_DIR)),
    ]
    for artifact, relative_path in (
        ("f5_stage_length_summary_csv", "data/F5_stage_length_summary.csv"),
        ("f5_backend_fluctuation_summary_csv", "data/F5_backend_fluctuation_summary.csv"),
        ("f5_sync_frequency_summary_csv", "data/F5_sync_frequency_summary.csv"),
        ("x6_queue_depth_sync_wait_csv", "data/X6_queue_depth_sync_wait_correlation.csv"),
        ("x7_dirty_ratio_throughput_csv", "data/X7_dirty_ratio_throughput_correlation.csv"),
        ("f23_workingset_offset_heatmap_csv", "data/F23_workingset_offset_heatmap.csv"),
        ("x8_workingset_sync_heatmap_csv", "data/X8_workingset_sync_heatmap.csv"),
        ("f22_ablation_contribution_csv", "data/F22_ablation_contribution.csv"),
        ("d2_effect_size_statistics_csv", "data/D2_effect_size_statistics.csv"),
    ):
        path = output_dir / relative_path
        if path.is_file():
            rows.append((artifact, bundle_relpath(output_dir, path)))
    if f15_exists:
        rows.append(("f15_frontend_resource_evolution_csv", "data/F15_frontend_resource_evolution.csv"))
    if f16_exists:
        rows.append(("f16_backend_writeback_evolution_csv", "data/F16_backend_writeback_evolution.csv"))
    if t4_fault_reliability_exists:
        rows.append(("t4_fault_reliability_summary_csv", "data/T4_fault_reliability_summary.csv"))
    if recovery_dir is not None:
        rows.extend(
            [
                ("recovery_result_json", relpath(recovery_dir / "result.json")),
                ("recovery_decision", relpath(recovery_dir / "decision.out")),
                ("recovery_phase_snapshots_dir", relpath(recovery_dir / "phase_snapshots")),
            ]
        )
    if ke6_dir is not None:
        rows.extend(
            [
                ("ke6_result_json", relpath(ke6_dir / "result.json")),
                ("ke6_result_tsv", relpath(ke6_dir / "result.tsv")),
            ]
        )
    if w4_parameter_matrix_exists:
        rows.append(("w4_parameter_matrix_csv", relpath(output_dir / "data/W4_parameter_matrix.csv")))
    if t5_completed:
        rows.append(("t5_ablation_results_csv", relpath(output_dir / "tables/T5_ablation_results.csv")))
        for suite_name, run_dirs in sorted(completed_t5_group_paths.items()):
            for lane, run_dir in sorted(run_dirs.items()):
                rows.append((f"{suite_name}_{lane}_run", run_dir))
    if runtime_context:
        for source_name, source_value in sorted((runtime_context.get("sources") or {}).items()):
            if isinstance(source_value, list):
                rows.append((source_name, "; ".join(str(item) for item in source_value)))
            else:
                rows.append((source_name, str(source_value)))
        for data_path in runtime_context.get("data_paths") or []:
            rows.append((f"runtime_data_{pathlib.Path(str(data_path)).stem}", str(data_path)))
    write_csv(output_dir / "indexes/data_index.csv", ("artifact", "path"), rows)
    write_csv(
        output_dir / "indexes/paper_figure_source_provenance.csv",
        ("figure", "source_run", "bench_entry", "build_type", "status"),
        paper_figure_source_provenance_rows(
            thesis_dir=thesis_dir,
            completion_evidence_dir=completion_evidence_dir,
        ),
    )
    d1_rows = [
        ("thesis", relpath(thesis_dir), "results.csv; aggregate_summary.json; logs/"),
        ("completion_evidence", relpath(completion_evidence_dir), "results.csv; aggregate_summary.json; logs/"),
        ("realworld", relpath(realworld_dir), "results.csv; aggregate_summary.json; logs/"),
        ("w4", relpath(w4_dir), "protocol_summary.json; suite_runs/w4/*/results.csv"),
        ("w4_protocol_events", relpath(w4_dir / "suite_runs/w4"), "*/logs/*.events.jsonl"),
        (
            "w4_parameter_matrix_create",
            "; ".join(
                relpath(path)
                for path in w4_parameter_matrix_source_paths()["w4_parameter_matrix_create"]
                if path.is_dir()
            ),
            "results.csv; aggregate_summary.json; manifest.json; decision.out",
        ),
        (
            "w4_parameter_matrix_update",
            "; ".join(
                relpath(path)
                for path in w4_parameter_matrix_source_paths()["w4_parameter_matrix_update"]
                if path.is_dir()
            ),
            "results.csv; aggregate_summary.json; manifest.json; decision.out",
        ),
        ("f5_working_set", relpath(DEFAULT_F5_SWEEP_DIR), "sweep_summary.tsv; per-run dirs"),
        ("f5_backend_fluctuation", relpath(fluctuation_dir), "decision.out; manifest.json; sweep_summary.csv; sweep_summary.json; per-profile thesis runs"),
        (
            "f5_sync_frequency",
            "; ".join(relpath(run_dir) for _, _, run_dir in DEFAULT_F5_SYNC_FREQUENCY_RUNS),
            "results.csv; aggregate_summary.json; manifest.json; decision.out; logs/",
        ),
        (
            "x8_joint_sweep",
            relpath(DEFAULT_X8_JOINT_SWEEP_DIR),
            "plan.csv; sweep_summary.csv; sweep_summary.json; decision.out; runs/*",
        ),
    ]
    archive_paths = archived_supplement_bundle_candidates()
    if archive_paths:
        d1_rows.append(
            (
                "supplement_archives",
                "; ".join(relpath(path) for path in archive_paths),
                "archived paper_supplement_bundle outputs and raw evidence fallback",
            )
        )
    if stage_length_available:
        d1_rows.append(
            (
                "f5_stage_length",
                "; ".join(relpath(run_dir) for _, run_dir in DEFAULT_F5_STAGE_LENGTH_RUNS),
                "summary.json; matrix_summary.tsv; runs/*",
            )
        )
    if lt2_dir_exists:
        d1_rows.append(
            (
                "lt2_runtime",
                relpath(DEFAULT_LT2_DIR),
                "summary.json; decision.out; system_timeseries.csv; capacity_runtime.jsonl; "
                "runs/lt2_acceptance_12h_worker_split_20260413_230436_gt_shm_read50_write50/*timeseries.csv",
            )
        )
    if recovery_dir is not None:
        d1_rows.append(("recovery", relpath(recovery_dir), "decision.out; result.json; phase_snapshots/"))
    if ke6_dir is not None:
        d1_rows.append(("ke6", relpath(ke6_dir), "result.tsv; result.json; scenario subdirs"))
        ke6_reliability_paths = sorted(
            {
                relpath(path)
                for paths in get_default_t4_reliability_scenario_runs().values()
                for path in paths
                if path.is_dir()
            }
        )
        if ke6_reliability_paths:
            d1_rows.append(
                (
                    "ke6_reliability_runs",
                    "; ".join(ke6_reliability_paths),
                    "result.json; decision.out",
                )
            )
    if runtime_context and runtime_context.get("sources"):
        runtime_paths = runtime_context["sources"].get("runtime_telemetry_run_dirs") or []
        if runtime_paths:
            d1_rows.append(("runtime_telemetry_runs", "; ".join(str(item) for item in runtime_paths), "runtime_telemetry_manifest.json; runtime_telemetry/*"))
        if runtime_context["sources"].get("runtime_recovery_dir"):
            d1_rows.append(("runtime_recovery", str(runtime_context["sources"]["runtime_recovery_dir"]), "result.json; lifecycle_events.jsonl; lifecycle_summary.json"))
        if runtime_context["sources"].get("runtime_ke6_dir"):
            d1_rows.append(("runtime_ke6", str(runtime_context["sources"]["runtime_ke6_dir"]), "result.json; result.tsv; per-scenario lifecycle_events.jsonl"))
    if t5_completed:
        t5_run_paths: List[str] = []
        for run_dirs in completed_t5_group_paths.values():
            t5_run_paths.extend(str(path) for path in run_dirs.values())
        d1_rows.append(
            (
                "t5_ablation_runs",
                "; ".join(sorted(t5_run_paths)),
                "results.csv; aggregate_summary.json; manifest.json; decision.out; logs/",
            )
        )
    write_csv(output_dir / "indexes/D1_raw_data_index.csv", ("dataset", "path", "key_artifacts"), d1_rows)
    d3_rows: List[Tuple[str, str]] = []
    for artifact, path in (
        ("lt2_pool_timeseries", DEFAULT_LT2_RUN_DIR / "pool_timeseries.csv"),
        ("lt2_mechanism_timeseries", DEFAULT_LT2_RUN_DIR / "mechanism_timeseries.csv"),
        ("lt2_tail_latency_timeseries", DEFAULT_LT2_RUN_DIR / "tail_latency_timeseries.csv"),
        ("lt2_system_timeseries", DEFAULT_LT2_DIR / "system_timeseries.csv"),
        ("lt2_runtime_guard_timeseries", DEFAULT_LT2_RUN_DIR / "runtime_guard_timeseries.csv"),
        ("lt2_capacity_runtime", DEFAULT_LT2_DIR / "capacity_runtime.jsonl"),
    ):
        if path.is_file():
            d3_rows.append((artifact, relpath(path)))
    for artifact, relative_path in (
        ("x6_queue_depth_sync_wait_csv", "data/X6_queue_depth_sync_wait_correlation.csv"),
        ("x7_dirty_ratio_throughput_csv", "data/X7_dirty_ratio_throughput_correlation.csv"),
        ("f15_frontend_resource_evolution_csv", "data/F15_frontend_resource_evolution.csv"),
        ("f16_backend_writeback_evolution_csv", "data/F16_backend_writeback_evolution.csv"),
        ("t4_fault_reliability_summary_csv", "data/T4_fault_reliability_summary.csv"),
    ):
        path = output_dir / relative_path
        if path.is_file():
            d3_rows.append((artifact, bundle_relpath(output_dir, path)))
    if recovery_dir is not None:
        d3_rows.append(("recovery_phase_snapshots", relpath(recovery_dir / "phase_snapshots")))
    if w4_parameter_matrix_exists:
        d3_rows.append(("w4_parameter_matrix_csv", "data/W4_parameter_matrix.csv"))
    if runtime_context:
        for data_path in runtime_context.get("data_paths") or []:
            normalized_path = normalize_bundle_reference(output_dir, data_path)
            if normalized_path:
                d3_rows.append((f"runtime_{pathlib.Path(str(normalized_path)).stem}", normalized_path))
        if runtime_context.get("sources", {}).get("runtime_recovery_dir"):
            runtime_recovery_dir = REPO_ROOT / str(runtime_context["sources"]["runtime_recovery_dir"])
            d3_rows.append(("runtime_recovery_lifecycle", relpath(runtime_recovery_dir / "lifecycle_events.jsonl")))
    write_csv(output_dir / "indexes/D3_runtime_state_index.csv", ("artifact", "path"), d3_rows)


def build_readme(output_dir: pathlib.Path,
                 figure_paths: Sequence[str],
                 t5_metadata: Dict[str, Any],
                 ke6_dir: Optional[pathlib.Path],
                 runtime_context: Optional[Dict[str, Any]] = None) -> None:
    t5_completed = bool(t5_metadata.get("completed"))
    t5_workloads = [str(item) for item in (t5_metadata.get("workloads") or []) if str(item)]
    has_t4_outputs = any(
        (output_dir / relative_path).is_file()
        for relative_path in ("tables/T4_recovery_phase_matrix.csv", "tables/T4_ke6_fault_matrix.csv")
    )
    table_items = ["T1", "T2", "T3"]
    if has_t4_outputs:
        table_items.append("T4")
    if t5_completed:
        table_items.append("T5")
    table_items.append("T6")
    table_line = f"- `tables/`：{'、'.join(table_items)}"
    if t5_completed:
        t5_scope = "扩展版" if len(t5_workloads) > 2 else "最小真实版"
        workload_text = "、".join(display_workload_label(workload) for workload in t5_workloads)
        t5_limit = (
            f"- T5 已完成真实{t5_scope}：三条 lane 均为真实 run，当前表覆盖 {len(t5_workloads)} 个 workload：{workload_text}。"
        )
    else:
        t5_limit = "- T5 仍未完成，未在本主包中伪装成交付项。"
    ke6_counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    ke6_summary = "本机未提供 KE6 本地证据"
    if ke6_dir is not None and ke6_dir.is_dir():
        ke6_counts = collect_t4_ke6_product_counts(ke6_dir)
        ke6_summary = format_t4_ke6_product_summary(ke6_dir)
    t4_limit = (
        f"- T4 的 KE6 表按产品相关故障口径纳入 {len(T4_KE6_PRODUCT_SCENARIOS)} 个 scenario；当前统计为 {ke6_summary}。"
        if has_t4_outputs
        else ""
    )
    limit_lines = [
        "- T3 同时保留长表和宽表。宽表中的 `avg/p95/p99 latency` 取同一 backend 下读写两侧均值中的较大值，读写拆分列也一并保留。"
    ]
    if t4_limit:
        limit_lines.append(t4_limit)
    runtime_line = "- 运行过程数据仍保留在 `data/` 与 `indexes/`；过程快照类弱图不纳入论文主图候选。"
    if runtime_context and runtime_context.get("figure_paths"):
        runtime_line = f"- 运行过程数据仍保留在 `data/` 与 `indexes/`；本次生成的 {len(runtime_context['figure_paths'])} 张过程快照类弱图已从论文主图候选中剔除。"
    f5_axes: List[str] = ["工作集规模"]
    if (output_dir / "data/F5_sync_frequency_summary.csv").is_file():
        f5_axes.append("同步频率")
    if (output_dir / "data/F5_backend_fluctuation_summary.csv").is_file():
        f5_axes.append("后端波动")
    if (output_dir / "data/F5_stage_length_summary.csv").is_file():
        f5_axes.append("阶段长度")
    limit_lines.extend(
        [
            t5_limit,
            "- D2 现在同时给出均值、标准差、95% 置信区间，以及按 backend 对比整理的效应量与区间重叠表；当前不额外引入外部统计库，所以不在主包里伪造 p 值。",
            "- T4 现在除产品相关故障矩阵外，额外给出跨多轮 KE6 run 的 scenario 级可靠性摘要；如果本机缺少 KE6 本地证据，则该部分会自然缺席。",
            "- CFITSIO 参数矩阵现在拆成对象网关主图和实现对照图；前台页池的 1GiB 越界点用“-”标示，不再误标成对象网关失败。",
            runtime_line,
            "- F4 `$R_T$` 重复实验数据仍保留在 `data/`，其中远端上传与本地释放解耦结果已吸收进 Fig. 6。",
            f"- F5 扫描数据仍覆盖 {'、'.join(f5_axes)} {len(f5_axes)} 条真实轴；对应低信息趋势图暂不放入论文主图。",
            "- X8 联合扫描仍保留在 `data/`，工作集与同步频率边界已吸收进 Fig. 6。",
            "- `figures/` 保留正文 Figure Slots 的 6 张 SVG；显式长稳态恢复证据图单独保留，附录、面板源和低信息图只保留数据表与索引以便审计。",
        ]
    )
    limit_lines.append("- 现有图项按论文可读性与证据密度筛选，不再追求旧编号清单的逐项覆盖。")
    display_figure_paths = [normalize_bundle_reference(output_dir, path) for path in filter_display_figure_paths(figure_paths, output_dir)]
    explicit_evidence_count = sum(1 for path in display_figure_paths if path in EXPLICIT_EVIDENCE_FIGURE_SET)
    explicit_evidence_line = (
        f"- `figures/`：另保留 {explicit_evidence_count} 张显式长稳态恢复证据图"
        if explicit_evidence_count
        else "- `figures/`：无额外显式长稳态恢复证据图"
    )
    text = "\n".join(
        [
            "# Tachyon 论文补件主包",
            "",
            "本目录按 `~/论文补件清单.md` 组织当前仓库里已经真实存在的补件材料；其中图项部分同时对齐 `~/论文补图清单.md`。",
            "",
            "子目录：",
            table_line,
            "- `figures/`：只保留论文正文 Figure Slots 的 6 张 SVG",
            explicit_evidence_line,
            "- `data/`：D2/D4 等直接可引用表",
            "- `indexes/`：原始产物与证据路径索引",
            "",
            "当前限制：",
            *limit_lines,
            "",
            "已生成图：",
            *[f"- `{p}`" for p in display_figure_paths],
            "",
        ]
    )
    write_text(output_dir / "README.md", text + "\n")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the paper supplement bundle from locally available artifacts.")
    parser.add_argument(
        "--output-dir",
        type=pathlib.Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write bundle outputs into.",
    )
    parser.add_argument(
        "--single-run-longrun-recovery-dir",
        type=pathlib.Path,
        default=None,
        help="Explicit H6B2 run dir for F26 single-run longrun recovery evidence.",
    )
    parser.add_argument(
        "--allow-single-run-recovery-smoke",
        action="store_true",
        help="Allow a short H6B2 single-run recovery smoke run and render it on its actual time axis.",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    output_dir = pathlib.Path(args.output_dir).resolve()
    single_run_longrun_recovery_dir = resolve_single_run_longrun_recovery_dir(
        getattr(args, "single_run_longrun_recovery_dir", None)
    )
    thesis_dir = DEFAULT_THESIS_DIR
    completion_evidence_dir = DEFAULT_COMPLETION_EVIDENCE_DIR
    realworld_dir = DEFAULT_REALWORLD_DIR
    w4_dir = DEFAULT_W4_DIR
    recovery_dir = (
        latest_existing_dir(discover_child_dirs_with_file(DEFAULT_RUNTIME_RECOVERY_SEARCH_ROOT, "result.json", T4_RECOVERY_PREFIXES))
        or latest_existing_dir((DEFAULT_RECOVERY_SMOKE_DIR,))
        or DEFAULT_RECOVERY_SMOKE_DIR
    )
    ke6_dir = (
        latest_existing_dir(discover_child_dirs_with_file(DEFAULT_RUNTIME_KE6_SEARCH_ROOT, "result.json", T4_KE6_PREFIXES))
        or latest_existing_dir((DEFAULT_KE6_DIR,))
        or DEFAULT_KE6_DIR
    )
    sweep_dir = DEFAULT_F5_SWEEP_DIR
    fluctuation_dir = DEFAULT_F5_BACKEND_FLUCTUATION_DIR
    recovery_available = recovery_dir.is_dir()
    ke6_available = ke6_dir.is_dir()
    archive_bundle = archived_supplement_bundle_path()

    if not thesis_dir.is_dir():
        raise SystemExit(f"missing thesis dir: {thesis_dir}")
    if not completion_evidence_dir.is_dir():
        raise SystemExit(f"missing completion evidence dir: {completion_evidence_dir}")
    if not realworld_dir.is_dir():
        raise SystemExit(f"missing real-world dir: {realworld_dir}")
    if not w4_dir.is_dir():
        raise SystemExit(f"missing w4 dir: {w4_dir}")
    if not fluctuation_dir.is_dir():
        raise SystemExit(f"missing f5 backend fluctuation dir: {fluctuation_dir}")

    output_dir.mkdir(parents=True, exist_ok=True)
    remove_excluded_paper_figures(output_dir)
    remove_outputs(
        output_dir,
        (
            "tables/T4_recovery_phase_matrix.csv",
            "tables/T4_ke6_fault_matrix.csv",
            "data/D4_recovery_contract_summary.csv",
            "data/T4_fault_reliability_summary.csv",
            "figures/x5_ke6_fault_heatmap.svg",
            "data/F15_frontend_resource_evolution.csv",
            "data/F16_backend_writeback_evolution.csv",
            "figures/f15_frontend_resource_evolution.svg",
            "figures/f16_backend_writeback_evolution.svg",
            "figures/f5_stage_length_throughput.svg",
            "figures/f5_stage_length_read_p99.svg",
            "figures/f4_realworld_write_p95_refactored.svg",
            "data/F4_realworld_write_p95_refactored.csv",
            "data/F4_realworld_write_p95_refactored_comparison.csv",
            "data/F4_api_ecdf_samples.csv",
            "data/F4_api_k_distribution.csv",
            "data/F4_api_k_vector.csv",
            "data/F4_api_call_vector.csv",
            "data/F4_residual_breakdown.csv",
            "figures/f4_api_ecdf.svg",
            "figures/f4_api_k_ecdf.svg",
            "figures/f4_api_k_ecdf_fitted_overlay.svg",
            "figures/f4_api_k_distribution_strip.svg",
            "figures/f4_api_k_distribution_density.svg",
            "figures/f4_api_k_vector.svg",
            "figures/f4_api_call_vector.svg",
            "figures/f4_residual_breakdown.svg",
            *EXCLUDED_PAPER_FIGURES,
        ),
    )

    write_csv(output_dir / "tables/T1_experiment_platform.csv", ("字段", "当前值", "来源"), collect_t1_rows())
    write_csv(
        output_dir / "tables/T2_workload_definition.csv",
        ("负载", "入口", "文件规模", "文件数量", "读写比例", "请求粒度", "并发度", "同步频率", "重复次数", "说明"),
        collect_t2_rows(),
    )

    t3_rows = build_t3_long_rows(thesis_dir, realworld_dir, w4_dir)
    write_csv(
        output_dir / "tables/T3_main_results.csv",
        T3_MAIN_RESULT_FIELDS,
        t3_rows,
    )
    write_csv(
        output_dir / "tables/T3_main_results_wide.csv",
        (
            "suite",
            "workload",
            "posix_total_time_s",
            "posix_throughput_mib_s",
            "posix_avg_latency_us",
            "posix_p95_us",
            "posix_p99_us",
            "posix_sync_wait_s",
            "posix_write_avg_latency_us",
            "posix_read_avg_latency_us",
            "posix_write_p95_us",
            "posix_read_p95_us",
            "posix_write_p99_us",
            "posix_read_p99_us",
            "ramfs_total_time_s",
            "ramfs_throughput_mib_s",
            "ramfs_avg_latency_us",
            "ramfs_p95_us",
            "ramfs_p99_us",
            "ramfs_sync_wait_s",
            "ramfs_write_avg_latency_us",
            "ramfs_read_avg_latency_us",
            "ramfs_write_p95_us",
            "ramfs_read_p95_us",
            "ramfs_write_p99_us",
            "ramfs_read_p99_us",
            "gateway_total_time_s",
            "gateway_throughput_mib_s",
            "gateway_avg_latency_us",
            "gateway_p95_us",
            "gateway_p99_us",
            "gateway_sync_wait_s",
            "gateway_write_avg_latency_us",
            "gateway_read_avg_latency_us",
            "gateway_write_p95_us",
            "gateway_read_p95_us",
            "gateway_write_p99_us",
            "gateway_read_p99_us",
            "source_run",
        ),
        build_t3_wide_rows(thesis_dir, realworld_dir, w4_dir),
    )
    write_csv(
        output_dir / "data/D2_summary_statistics.csv",
        ("suite", "workload", "backend", "metric", "count", "mean", "stddev", "ci95_half_width", "ci95_lower", "ci95_upper"),
        build_d2_rows(thesis_dir, realworld_dir, w4_dir),
    )
    write_csv(
        output_dir / "data/D2_effect_size_statistics.csv",
        (
            "suite",
            "workload",
            "metric",
            "baseline_backend",
            "compared_backend",
            "baseline_count",
            "compared_count",
            "baseline_mean",
            "compared_mean",
            "mean_delta",
            "cohen_d",
            "effect_magnitude",
            "ci_overlap_ratio",
            "p_value",
            "significance_note",
        ),
        build_d2_effect_rows(thesis_dir, realworld_dir, w4_dir),
    )

    if recovery_available:
        write_csv(
            output_dir / "tables/T4_recovery_phase_matrix.csv",
            ("phase", "session_id", "system_state", "sync_request_seq", "sync_ack_seq", "sync_ack_errno", "resident_pages", "dirty_pages", "pinned_pages", "max_write_epoch", "max_committed_epoch", "dirty_orphan", "length_expected", "length_recovered", "hash_match"),
            build_t4_recovery_rows(recovery_dir),
        )
    else:
        remove_outputs(output_dir, ("tables/T4_recovery_phase_matrix.csv", "data/D4_recovery_contract_summary.csv"))
    if ke6_available:
        write_csv(
            output_dir / "tables/T4_ke6_fault_matrix.csv",
            (
                "scenario",
                "kill_phase_requested",
                "kill_phase_triggered",
                "kill_phase_gate_ok",
                "fault_class",
                "fault_stage",
                "expected_result",
                "actual_result",
                "recover_result",
                "final_result",
                "fault_observed_stage",
                "fault_time_snapshot_phase",
                "fault_time_system_state",
                "fault_time_session_id",
                "fault_time_sync_request_seq",
                "fault_time_sync_ack_seq",
                "fault_time_sync_ack_errno",
                "fault_time_write_epoch",
                "fault_time_committed_epoch",
                "fault_time_dirty_pages",
                "fault_time_pinned_pages",
                "fault_time_dirty_orphan",
                "session_id_before",
                "session_id_after_kill",
                "session_id_after_recover",
                "session_id_after_restart_ready",
                "contract_ok",
                "phase_snapshots_dir",
            ),
            build_t4_ke6_rows(ke6_dir),
        )
        write_csv(
            output_dir / "data/T4_fault_reliability_summary.csv",
            (
                "scenario",
                "total_runs",
                "pass_count",
                "fail_count",
                "skip_count",
                "pass_rate",
                "dominant_fault_stage",
                "dominant_actual_result",
                "source_run_ids",
            ),
            build_t4_fault_reliability_rows(discover_t4_reliability_scenario_runs()),
        )
    else:
        remove_outputs(output_dir, ("tables/T4_ke6_fault_matrix.csv", "data/T4_fault_reliability_summary.csv"))
    w4_parameter_rows = build_w4_parameter_matrix_rows()
    if w4_parameter_rows:
        write_csv(
            output_dir / "data/W4_parameter_matrix.csv",
            (
                "profile",
                "workload",
                "backend",
                "case_label",
                "image_bytes",
                "block_bytes",
                "header_update_interval_bytes",
                "flush_interval_ops",
                "update_bytes",
            "update_count",
            "status",
            "failure_class",
            "elapsed_seconds",
            "throughput_mib_per_s",
            "sync_wait_seconds",
            "write_p95_us",
                "write_p99_us",
                "source_result_csv",
            ),
            w4_parameter_rows,
        )
    else:
        w4_parameter_path = output_dir / "data/W4_parameter_matrix.csv"
        if w4_parameter_path.exists():
            w4_parameter_path.unlink()
    t5_rows = build_t5_rows()
    if t5_rows:
        write_csv(
            output_dir / "tables/T5_ablation_results.csv",
            (
                "ablation_item",
                "variant",
                "baseline_variant",
                "workload",
                "elapsed_delta_pct",
                "throughput_delta_pct",
                "avg_latency_delta_pct",
                "p95_delta_pct",
                "p99_delta_pct",
                "sync_wait_delta_pct",
                "benefit_breakdown",
                "lane_definition",
                "validity_note",
                "source_run",
            ),
            t5_rows,
        )
    else:
        t5_path = output_dir / "tables/T5_ablation_results.csv"
        if t5_path.exists():
            t5_path.unlink()
    write_csv(
        output_dir / "tables/T6_claim_evidence_mapping.csv",
        ("主张", "证据类型", "章节", "图表编号", "状态", "当前证据"),
        build_t6_rows(ke6_dir, fluctuation_dir),
    )

    if recovery_available:
        write_csv(
            output_dir / "data/D4_recovery_contract_summary.csv",
            ("phase", "session_id", "system_state", "sync_request_seq", "sync_ack_seq", "sync_ack_errno", "resident_pages", "dirty_pages", "pinned_pages", "max_write_epoch", "max_committed_epoch", "dirty_orphan", "length_expected", "length_recovered", "hash_match"),
            build_t4_recovery_rows(recovery_dir),
        )
    elif archive_bundle is not None:
        restore_t4_outputs_from_archive(output_dir, archive_bundle)

    write_auxiliary_figures = WRITE_AUXILIARY_PAPER_FIGURES

    figure_paths: List[str] = []
    figure_paths.extend(generate_f123_sources(output_dir, write_auxiliary_figures=write_auxiliary_figures))
    figure_paths.extend(generate_f2_write_confirmation_lifecycle(output_dir))
    figure_paths.extend(generate_f6_f13_sources(output_dir, write_auxiliary_figures=write_auxiliary_figures))
    figure_paths.extend(generate_f4_figures(output_dir, thesis_dir, realworld_dir, write_auxiliary_figures=write_auxiliary_figures))
    figure_paths.extend(generate_chapter5_materials(
        output_dir,
        thesis_dir,
        realworld_dir,
        w4_dir,
        residual_thesis_dir=completion_evidence_dir,
        write_auxiliary_figures=write_auxiliary_figures,
    ))
    figure_paths.extend(generate_f4_rt_closure_figures(
        output_dir,
        DEFAULT_F4_RT_CLOSURE_RUN_DIR,
        write_auxiliary_figures=write_auxiliary_figures,
    ))
    figure_paths.extend(generate_f4_write_p95_from_current_data(output_dir, write_auxiliary_figures=write_auxiliary_figures))
    stage_summary_csv = write_f5_stage_length_summary(output_dir, DEFAULT_F5_STAGE_LENGTH_RUNS)
    fluctuation_summary_csv = write_f5_backend_fluctuation_summary(output_dir, fluctuation_dir)
    sync_summary_csv = write_f5_sync_frequency_summary(output_dir, DEFAULT_F5_SYNC_FREQUENCY_RUNS)
    figure_paths.extend(generate_f5_figures(
        output_dir,
        sweep_dir,
        DEFAULT_F5_STAGE_LENGTH_RUNS,
        write_auxiliary_figures=write_auxiliary_figures,
    ))
    figure_paths.extend(generate_f5_backend_fluctuation_figures(
        output_dir,
        fluctuation_dir,
        write_auxiliary_figures=write_auxiliary_figures,
    ))
    figure_paths.extend(generate_f5_sync_frequency_figures(
        output_dir,
        DEFAULT_F5_SYNC_FREQUENCY_RUNS,
        write_auxiliary_figures=write_auxiliary_figures,
    ))
    figure_paths.extend(generate_f23_workingset_offset_heatmap(output_dir, w4_dir, write_auxiliary_figures=write_auxiliary_figures))
    figure_paths.extend(generate_x8_joint_sweep_heatmap(
        output_dir,
        DEFAULT_X8_JOINT_SWEEP_DIR,
        write_auxiliary_figures=write_auxiliary_figures,
    ))
    figure_paths.extend(generate_f6_boundary_decoupling_figure(output_dir))
    figure_paths.extend(generate_f15_frontend_resource_figure(
        output_dir,
        DEFAULT_LT2_RUN_DIR,
        write_auxiliary_figures=write_auxiliary_figures,
    ))
    figure_paths.extend(generate_f16_backend_writeback_figure(
        output_dir,
        DEFAULT_LT2_RUN_DIR,
        write_auxiliary_figures=write_auxiliary_figures,
    ))
    figure_paths.extend(generate_f22_ablation_contribution_figure(output_dir, write_auxiliary_figures=write_auxiliary_figures))
    runtime_context = generate_runtime_figure_artifacts(output_dir, write_auxiliary_figures=write_auxiliary_figures)
    figure_paths.extend(runtime_context.get("figure_paths") or [])
    if single_run_longrun_recovery_dir is not None:
        figure_paths.extend(generate_f26_single_run_longrun_recovery(
            output_dir,
            single_run_longrun_recovery_dir,
            allow_smoke=getattr(args, "allow_single_run_recovery_smoke", False),
            write_auxiliary_figures=write_auxiliary_figures,
        ))
        runtime_context.setdefault("sources", {})["single_run_longrun_recovery_dir"] = relpath(single_run_longrun_recovery_dir)
        runtime_context.setdefault("data_paths", []).extend(single_run_longrun_recovery_data_paths(output_dir))
    figure_paths.extend(generate_f26_applicability_map(output_dir, sweep_dir, write_auxiliary_figures=write_auxiliary_figures))
    if ke6_available:
        figure_paths.extend(generate_x5_ke6_fault_heatmap(output_dir, ke6_dir, write_auxiliary_figures=write_auxiliary_figures))
    figure_paths.extend(generate_w4_parameter_matrix_figure(output_dir, write_auxiliary_figures=write_auxiliary_figures))
    restored_outputs = restore_outputs_from_archives(
        output_dir,
        (
            "data/F5_stage_length_summary.csv",
            "data/F15_frontend_resource_evolution.csv",
            "data/F16_backend_writeback_evolution.csv",
            "data/F14_runtime_overview.csv",
            "data/F17_sync_sequence_timeseries.csv",
            "data/F18_epoch_progress_timeseries.csv",
            "data/F19_barrier_window_timeseries.csv",
            "data/F20_fault_injection_timeline.csv",
            "data/F21_recovery_convergence_timeline.csv",
            "data/F24_object_request_mix.csv",
            "data/F25_recovery_stage_durations.csv",
            "data/X1_sequential_single_run_timeseries.csv",
            "data/X2_random64k_single_run_timeseries.csv",
            "data/X3_mixed_single_run_timeseries.csv",
            "data/X4_pipeline_transform_single_run_timeseries.csv",
            "data/X10_abnormal_sample_snapshots.csv",
            *(
                (
                    "figures/f5_stage_length_throughput.svg",
                    "figures/f5_stage_length_read_p99.svg",
                    "figures/f15_frontend_resource_evolution.svg",
                    "figures/f16_backend_writeback_evolution.svg",
                    "figures/f14_runtime_overview.svg",
                    "figures/f17_sync_sequence.svg",
                    "figures/f18_epoch_progress.svg",
                    "figures/f19_barrier_window.svg",
                    "figures/f20_fault_injection_timeline.svg",
                    "figures/f21_recovery_convergence.svg",
                    "figures/f24_object_request_mix.svg",
                    "figures/f25_recovery_stage_durations.svg",
                    "figures/x1_sequential_single_run.svg",
                    "figures/x2_random64k_single_run.svg",
                    "figures/x3_mixed_single_run.svg",
                    "figures/x4_pipeline_transform_single_run.svg",
                    "figures/x10_abnormal_sample_snapshots.svg",
                )
                if write_auxiliary_figures
                else ()
            ),
        ),
    )
    for relative_path in restored_outputs:
        if relative_path.startswith("figures/"):
            figure_paths.append(relative_path)
        elif relative_path.startswith("data/"):
            runtime_context.setdefault("data_paths", []).append(relative_path)
    if stage_summary_csv is None and (output_dir / "data/F5_stage_length_summary.csv").is_file():
        stage_summary_csv = output_dir / "data/F5_stage_length_summary.csv"
    build_f5_index(
        output_dir,
        sweep_dir,
        DEFAULT_F5_STAGE_LENGTH_RUNS,
        stage_summary_csv,
        fluctuation_dir,
        fluctuation_summary_csv,
        sync_summary_csv,
        DEFAULT_F5_SYNC_FREQUENCY_RUNS,
    )
    t5_metadata = build_t5_metadata(t5_rows)
    build_data_indexes(
        output_dir,
        thesis_dir,
        completion_evidence_dir,
        realworld_dir,
        w4_dir,
        recovery_dir if recovery_available else None,
        ke6_dir if ke6_available else None,
        fluctuation_dir,
        t5_metadata,
        runtime_context,
    )
    write_figure_curation_decision(output_dir)
    figure_paths = filter_display_figure_paths(figure_paths)
    remove_excluded_paper_figures(output_dir)
    postprocess_bundle_svgs_for_print(output_dir, figure_paths)
    include_existing_figure_paths(output_dir, figure_paths)
    remove_excluded_paper_figures(output_dir)
    figure_paths = sorted(
        str(path.relative_to(output_dir))
        for path in (output_dir / "figures").glob("*.svg")
        if path.is_file()
    )
    build_readme(output_dir, figure_paths, t5_metadata, ke6_dir if ke6_available else None, runtime_context)

    index_payload = {
        "tables": sorted(str(path.relative_to(output_dir)) for path in (output_dir / "tables").glob("*.csv")),
        "figures": sorted(
            str(path.relative_to(output_dir))
            for path in (output_dir / "figures").glob("*")
            if path.is_file()
        ),
        "data": sorted(str(path.relative_to(output_dir)) for path in (output_dir / "data").glob("*.csv")),
        "indexes": sorted(str(path.relative_to(output_dir)) for path in (output_dir / "indexes").glob("*")),
        "sources": {
            "thesis": relpath(thesis_dir),
            "completion_evidence": relpath(completion_evidence_dir),
            "realworld": relpath(realworld_dir),
            "w4": relpath(w4_dir),
            "f5_working_set": relpath(sweep_dir),
            "f5_backend_fluctuation": relpath(fluctuation_dir),
            "f5_sync_frequency_runs": {label: relpath(run_dir) for label, _, run_dir in DEFAULT_F5_SYNC_FREQUENCY_RUNS},
            "x8_joint_sweep": relpath(DEFAULT_X8_JOINT_SWEEP_DIR),
            "t5_thesis_runs": (t5_metadata.get("group_paths") or {}).get("t5_thesis", {}),
            "t5_realworld_runs": (t5_metadata.get("group_paths") or {}).get("t5_realworld", {}),
            "t5_thesis_extended_runs": (t5_metadata.get("group_paths") or {}).get("t5_thesis_extended", {}),
            "t5_cfitsio_runs": (t5_metadata.get("group_paths") or {}).get("t5_cfitsio", {}),
            "t5_workloads": t5_metadata.get("workloads") or [],
            "runtime_context": runtime_context.get("sources") or {},
            "f4_rt_closure": relpath(DEFAULT_F4_RT_CLOSURE_RUN_DIR),
        },
    }
    archive_paths = archived_supplement_bundle_candidates()
    if archive_paths:
        index_payload["sources"]["supplement_archives"] = [relpath(path) for path in archive_paths]
    if (output_dir / "data/F5_stage_length_summary.csv").is_file():
        index_payload["sources"]["f5_stage_length_runs"] = [relpath(run_dir) for _, run_dir in DEFAULT_F5_STAGE_LENGTH_RUNS]
        index_payload["sources"]["lt2_12h_policy"] = "retained_existing_longtest_result"
    if recovery_available:
        index_payload["sources"]["recovery"] = relpath(recovery_dir)
    if ke6_available:
        index_payload["sources"]["ke6"] = relpath(ke6_dir)
    write_json(output_dir / "indexes/bundle_index.json", index_payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
