# H6 测试统一蓝图（H6.b.1.b.5.a）

> Historical record from an earlier H6 review cycle. Preserve the technical conclusions, but do not treat this file as current contributor workflow guidance.

## 任务目标与边界
- 目标：形成可机审、可复算、可直接驱动 `H6.b.1.b.5` 落地的全测试统一蓝图。
- 边界：仅输出治理与门禁基线，不修改 `src/**`、`tests/**`、`CMakeLists.txt` 与脚本执行逻辑。

## 审查后修订摘要
- 修复 benchmark 命令与真实 CLI 对齐：仅使用 `run_suite.py --mode baseline|noisy|both` 与 `run_thesis_final_suite.py --total-bytes/--output`。
- 修复 PR 层假绿：统一使用 `ctest --test-dir build`，并增加 `-N` 零测试阻塞检查。
- 统一阈值优先级：`gate_policy` 阈值高于 `mode_matrix`；PR smoke 为 `repeat=1` 例外，其他层 `repeat>=3`。
- 补齐语义闭环：`read` 负例收紧为 `-1 且 errno=ENOENT`；并发/恢复/性能维度绑定到可执行 gate case。
- 增加可运维规则：preflight、`RC77 -> BLOCKED_ENV`、硬件指纹缺失阻塞。
- 补齐样本到 case 映射：inventory 20 与 mode case 20 对齐。

## 全测试资产盘点
- 覆盖家族：`tests/unit`、`tests/internal`、`tests/integration`、`tests/scripts`、`tests/benchmarks`。
- 盘点计数（见 `/tmp/h6b1b5a_inventory.out`）：
- `SAMPLE_UNIT=3`
- `SAMPLE_INTERNAL=4`
- `SAMPLE_INTEGRATION=4`
- `SAMPLE_SCRIPTS=5`
- `SAMPLE_BENCHMARKS=4`
- `SAMPLE_TOTAL=20`
- `SAMPLE_RECOUNT_MATCH=1`

## Mode 矩阵（CSV）
```csv
test_family,mode,case_id,objective,command,dependency,pass_threshold,blocker_condition,owner_task
unit,diagnostic,UNIT_RINGBUFFER_INITIALSTATE,verify ring buffer init invariants,ctest --test-dir build -R '^RingBufferTest\.InitialState$' --output-on-failure,build tests and gtest binary,rc equals 0,missing binary or assertion failure,H6.b.1.b.5
unit,gating,UNIT_RINGBUFFER_FIFOORDER,guard FIFO ordering contract,ctest --test-dir build -R '^RingBufferTest\.FifoOrder$' --output-on-failure,build tests and gtest binary,rc equals 0 and deterministic order in 3 reruns,flaky ordering across reruns,H6.b.1.b.5
unit,stress,UNIT_RINGBUFFER_CONCURRENT_STRESS,stress concurrent ring buffer path,for i in 1 2 3; do ctest --test-dir build -R '^RingBufferTest\.ConcurrentMPSC$' --output-on-failure || exit 1; done,build tests and gtest binary,all 3 rounds rc equals 0,any round fails or timeout,H6.b.1.b.5
internal,diagnostic,INTERNAL_LAYOUT_SANITY,validate allocator layout compatibility,ctest --test-dir build -R '^test_layout$' --output-on-failure,build tests and shm support,rc equals 0,layout probe mismatch,H6.b.1.b.5
internal,gating,INTERNAL_ALLOC_GUARD,validate allocation contract stability,ctest --test-dir build -R '^test_alloc$' --output-on-failure,build tests and shm support,rc equals 0,allocation contract regression,H6.b.1.b.5
internal,stress,INTERNAL_CONCURRENCY_STRESS,stress lock free path determinism,for i in 1 2 3; do ctest --test-dir build -R '^test_concurrency$' --output-on-failure || exit 1; done,build tests and pthread,all 3 rounds rc equals 0 and race marker count equals 0,deadlock or race marker detected,H6.b.1.b.5
internal,long_window,INTERNAL_SHM_RECLAIM_LONGWINDOW,observe shm reclaim stability in long window,for i in 1 2 3 4 5; do ctest --test-dir build -R '^test_shm$' --output-on-failure || exit 1; done,build tests and shm,all 5 rounds rc equals 0,memory growth or reclaim stall,H6.b.1.b.5
integration,diagnostic,INT_DEMO_READ_SIMPLE_VISIBILITY,check read visibility baseline,ctest --test-dir build -R '^demo_read_simple$' --output-on-failure,build integration binaries,rc equals 0,read visibility regression,H6.b.1.b.5
integration,gating,INT_DEMO_MAIN_GATING,validate main integration contract,ctest --test-dir build -R '^demo_main$' --output-on-failure,build integration binaries,rc equals 0,main flow regression,H6.b.1.b.5
integration,stress,INT_DEMO_ZOMBIE_STRESS,stress zombie cleanup and recovery,for i in 1 2 3; do ctest --test-dir build -R '^demo_zombie$' --output-on-failure || exit 1; done,build integration binaries,all 3 rounds rc equals 0,hang or cleanup regression,H6.b.1.b.5
integration,long_window,INT_DEMO_CRASH_RECOVERY_LONGWINDOW,track crash recovery long window behavior,for i in 1 2 3; do ctest --test-dir build -R '^demo_crash$' --output-on-failure || exit 1; done,build integration binaries,all 3 rounds rc equals 0,recovery regression,H6.b.1.b.5
scripts,diagnostic,SCRIPT_READ_MISS_DIAGNOSTIC,exercise diagnostic rollback script,READ_MISS_MODE=diagnostic bash tests/scripts/test_read_miss_rollback.sh,tachyon.env aws timeout and binaries,rc equals 0 and required markers present,marker missing or rc not 0,H6.b.1.b.5
scripts,gating,SCRIPT_READ_MISS_GATING,exercise gating rollback script,READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh,tachyon.env aws timeout and binaries,rc equals 0 and required markers present,marker missing or rc not 0,H6.b.1.b.5
scripts,stress,SCRIPT_READ_MISS_STRESS_10R,validate stress rounds marker completeness,READ_MISS_MODE=gating READ_MISS_STRESS_ROUNDS=10 bash tests/scripts/test_read_miss_rollback_stress.sh,tachyon.env aws timeout and binaries,rc equals 0 and fail count equals 0,any round fail or marker missing,H6.b.1.b.5
scripts,long_window,SCRIPT_RECOVERY_AUTO_LONGWINDOW,track recovery auto stability long window,for i in 1 2 3 4 5; do bash tests/scripts/test_recovery_auto.sh || exit 1; done,tachyon.env aws timeout and binaries,all 5 rounds rc equals 0,intermittent recovery failure,H6.b.1.b.5
scripts,long_window,SCRIPT_BACKPRESSURE_LONGWINDOW,track backpressure guard long window,for i in 1 2 3 4 5; do bash tests/scripts/test_backpressure_guard.sh || exit 1; done,tachyon.env aws timeout and binaries,all 5 rounds rc equals 0,backpressure guard regression,H6.b.1.b.5
benchmarks,diagnostic,BENCH_BASELINE_SMOKE,collect baseline smoke metrics,python3 tests/benchmarks/run_suite.py --mode baseline --total-bytes 1073741824 --output tests/benchmarks/results_pr_smoke.csv,python3 perf and benchmark binaries,rc equals 0 and output contains throughput_mib_per_s latency_p95_ms latency_p99_ms,missing metric field or rc not 0,H6.b.1.b.5
benchmarks,gating,BENCH_BASELINE_GATING,collect gating baseline metrics,python3 tests/benchmarks/run_suite.py --mode baseline --total-bytes 2147483648 --output tests/benchmarks/results_gating.csv,python3 perf and benchmark binaries,rc equals 0 and output contains throughput_mib_per_s latency_p95_ms latency_p99_ms,missing metric field or rc not 0,H6.b.1.b.5
benchmarks,stress,BENCH_PREMERGE_BOTH_X3,measure baseline and noisy drift in premerge,for i in 1 2 3; do python3 tests/benchmarks/run_suite.py --mode both --total-bytes 2147483648 --output tests/benchmarks/results_premerge_${i}.csv || exit 1; done,python3 perf and benchmark binaries plus stable host,all 3 rounds produce median p95 p99 and stay within threshold plus noise band,threshold breach or missing metrics,H6.b.1.b.5
benchmarks,long_window,BENCH_THESIS_FINAL_X3,run full thesis final suite long window,for i in 1 2 3; do python3 tests/benchmarks/run_thesis_final_suite.py --total-bytes 536870912 --output tests/benchmarks/thesis_longwindow_${i}.csv || exit 1; done,python3 benchmark binaries and stable host,all 3 rounds produce median p95 p99 and stay within release budget,threshold breach or missing metrics,H6.b.1.b.5
```

## 语义维度矩阵（CSV）
```csv
semantic_dim,test_family,mode,pos_case_id,neg_case_id,assertion_key,metric_key,pass_rule,risk_level,gap_status,next_action
access/stat/open/read 一致性,integration,diagnostic,POS_ACCESS_EXISTING_KEY,NEG_ACCESS_MISSING_KEY,access_consistency,errno_visibility,pos returns 0 and neg returns ENOENT,high,closed,bind to machine assert in H6.b.1.b.5 first wave
access/stat/open/read 一致性,integration,diagnostic,POS_STAT_EXISTING_KEY,NEG_STAT_MISSING_KEY,stat_consistency,stat_errno_and_size,pos stat returns valid size and neg returns ENOENT,high,closed,bind to machine assert in H6.b.1.b.5 first wave
access/stat/open/read 一致性,integration,gating,POS_OPEN_EXISTING_KEY,NEG_OPEN_MISSING_KEY,open_consistency,open_errno,pos open returns valid fd and neg returns ENOENT,high,closed,bind to machine assert in H6.b.1.b.5 first wave
access/stat/open/read 一致性,scripts,gating,POS_READ_EXISTING_KEY,NEG_READ_MISSING_KEY,read_consistency,read_errno_and_rc,pos read bytes greater than 0 and neg read returns -1 with ENOENT,high,closed,bind to machine assert in H6.b.1.b.5 first wave
并发时序,internal,stress,POS_LOCKFREE_ORDERING,NEG_RACE_REORDER,concurrency_ordering,race_marker_count,pass when no deadlock and race markers equal 0,high,closed,link to INTERNAL_CONCURRENCY_STRESS gate case
恢复语义,scripts,long_window,POS_RECOVERY_REPLAY_OK,NEG_RECOVERY_PARTIAL_APPLY,recovery_atomicity,recovery_success_ratio,pass when replay success ratio equals 100 percent,high,closed,link to SCRIPT_RECOVERY_AUTO_LONGWINDOW gate case
环境依赖,scripts,gating,POS_ENV_COMPLETE,NEG_ENV_MISSING_CRED,env_dependency_guard,preflight_pass_rate,pass when env complete passes and missing env exits with RC77,medium,closed,apply RC77 BLOCKED_ENV policy
性能/长尾,benchmarks,stress,POS_NOISY_WITHIN_BAND,NEG_P99_OVER_BAND,tail_latency_budget,throughput_median_p95_p99_volatility,pass when all metrics stay within threshold plus noise band,high,closed,link to BENCH_PREMERGE_BOTH_X3 gate case
性能/长尾,benchmarks,long_window,POS_RELEASE_STABLE_X3,NEG_RELEASE_FLAP_X3,release_stability,throughput_median_p95_p99_volatility,pass when 3 rounds satisfy release budget and no flap,high,closed,link to BENCH_THESIS_FINAL_X3 gate case
```

## 分层门禁方案（修订版）
```text
# H6.b.1.b.5.a Layered Gate Policy

GLOBAL_PRIORITY=gate_policy_threshold_over_mode_matrix
GLOBAL_PRECHECK=verify tachyon.env S3 env vars aws perf timeout and required binaries before running gates
GLOBAL_RC_POLICY=rc0 pass rc77 blocked_env rc_other blocked
GLOBAL_METRIC_POLICY=throughput plus median plus p95 plus p99 plus volatility are all mandatory
GLOBAL_BENCHMARK_REPEAT_POLICY=PR smoke repeat 1 exception premerge long_window release repeat >= 3 mandatory
GLOBAL_BENCHMARK_BLOCK_ON_MISSING=missing hardware fingerprint or missing mandatory metrics causes block

LAYER=PR 快速层
MIN_COMMANDS=ctest --test-dir build -N -R '^RingBufferTest\.' | grep -Eq 'Total Tests: [1-9]' ; ctest --test-dir build -R '^RingBufferTest\.' --output-on-failure ; ctest --test-dir build -R '^test_layout$' --output-on-failure ; READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh ; python3 tests/benchmarks/run_suite.py --mode baseline --total-bytes 1073741824 --output tests/benchmarks/results_pr_smoke.csv
PASS_THRESHOLD=all commands rc equals 0 and benchmark csv contains throughput_mib_per_s latency_p95_ms latency_p99_ms
BLOCKER_CONDITION=any command rc not 0 or zero test matched or mandatory metric missing
ESCALATION_PATH=rerun failed command once with full log then escalate to premerge targeted rerun ticket
BENCHMARK_SCOPE=smoke only baseline one run
BENCHMARK_REPEAT=1

LAYER=预合并层
MIN_COMMANDS=READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh ; READ_MISS_MODE=gating READ_MISS_STRESS_ROUNDS=10 bash tests/scripts/test_read_miss_rollback_stress.sh ; bash tests/scripts/test_recovery_auto.sh ; for i in 1 2 3; do python3 tests/benchmarks/run_suite.py --mode both --total-bytes 2147483648 --output tests/benchmarks/results_premerge_${i}.csv || exit 1; done ; for i in 1 2 3; do python3 tests/benchmarks/run_thesis_final_suite.py --total-bytes 536870912 --output tests/benchmarks/thesis_premerge_${i}.csv || exit 1; done
PASS_THRESHOLD=functional tests pass and throughput median delta <=5 percent and latency p95 <=8 percent and latency p99 <=10 percent and volatility <=6 percent
BLOCKER_CONDITION=functional fail or threshold breach or missing hardware fingerprint or missing mandatory metrics
ESCALATION_PATH=bisect failing family rerun diagnostic collect artifacts and assign patch owner remediation
BENCHMARK_SCOPE=full benchmark including run_suite both and thesis_final
BENCHMARK_REPEAT=3

LAYER=长窗稳定层
MIN_COMMANDS=READ_MISS_MODE=gating READ_MISS_STRESS_ROUNDS=10 bash tests/scripts/test_read_miss_rollback_stress.sh ; for i in 1 2 3 4 5; do bash tests/scripts/test_recovery_auto.sh || exit 1; done ; for i in 1 2 3; do python3 tests/benchmarks/run_suite.py --mode both --total-bytes 2147483648 --output tests/benchmarks/results_longwindow_${i}.csv || exit 1; done ; for i in 1 2 3; do python3 tests/benchmarks/run_thesis_final_suite.py --total-bytes 536870912 --output tests/benchmarks/thesis_longwindow_${i}.csv || exit 1; done
PASS_THRESHOLD=long window remains stable and throughput median delta <=8 percent and latency p95 <=10 percent and latency p99 <=12 percent and volatility <=8 percent
BLOCKER_CONDITION=instability marker or threshold breach or missing hardware fingerprint or missing mandatory metrics
ESCALATION_PATH=freeze merge collect perf evidence open root cause task and require release review approval
BENCHMARK_SCOPE=full benchmark long window quant thresholds
BENCHMARK_REPEAT=3

LAYER=发布层
MIN_COMMANDS=for i in 1 2 3; do python3 tests/benchmarks/run_suite.py --mode both --total-bytes 2147483648 --output tests/benchmarks/results_release_${i}.csv || exit 1; done ; for i in 1 2 3; do python3 tests/benchmarks/run_thesis_final_suite.py --total-bytes 536870912 --output tests/benchmarks/thesis_release_${i}.csv || exit 1; done
PASS_THRESHOLD=throughput median delta <=5 percent and latency p95 <=8 percent and latency p99 <=10 percent and volatility <=5 percent across 3 reruns
BLOCKER_CONDITION=threshold breach or missing artifact or unreproducible median or missing hardware fingerprint
ESCALATION_PATH=release hold run rollback candidate then unblock only after release review approval
BENCHMARK_SCOPE=full benchmark mandatory
BENCHMARK_REPEAT=3

# Benchmark baseline comparison protocol
HARDWARE_FINGERPRINT_REQUIRED=cpu_model memory_bytes logical_cores kernel_version storage_type
REPEAT_POLICY=PR smoke repeat 1 exception premerge long_window release repeat >= 3
STAT_AGGREGATION=median plus p95 plus p99 plus volatility required
DEGRADATION_RULE=fail when observed_delta > threshold + noise_band
NOISE_BAND=default 3 percent and tune only with evidence
RC77_POLICY=treat RC77 as BLOCKED_ENV and do not count as implementation failure
```

## H6.b.1.b.5 实施输入（修订版）
```text
# H6.b.1.b.5 Implementation Input Checklist

## 第一批机审断言（优先 access stat open read 语义一致性）
1. access_consistency_pair: POS_ACCESS_EXISTING_KEY vs NEG_ACCESS_MISSING_KEY
2. stat_consistency_pair: POS_STAT_EXISTING_KEY vs NEG_STAT_MISSING_KEY
3. open_consistency_pair: POS_OPEN_EXISTING_KEY vs NEG_OPEN_MISSING_KEY
4. read_consistency_pair: POS_READ_EXISTING_KEY vs NEG_READ_MISSING_KEY with errno ENOENT on negative case

## 边界场景实施顺序与可机审绑定
1. preload budget 边界
   - case_id: PRELOAD_BUDGET_BOUNDARY_PAIR
   - command: READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh
   - pass_threshold: required markers complete and UNKNOWN to READY transition visible
   - blocker_condition: marker missing or rc not 0
2. 高基数 key 边界
   - case_id: HIGH_CARDINALITY_KEY_PAIR
   - command: READ_MISS_MODE=gating READ_MISS_STRESS_ROUNDS=10 bash tests/scripts/test_read_miss_rollback_stress.sh
   - pass_threshold: fail count equals 0 and marker completeness equals 1
   - blocker_condition: any round fail or marker missing
3. 跨会话读写边界
   - case_id: CROSS_SESSION_RW_PAIR
   - command: for i in 1 2 3; do bash tests/scripts/test_recovery_auto.sh || exit 1; done
   - pass_threshold: all rounds rc equals 0 and recovery markers complete
   - blocker_condition: any round fail or marker missing

## access stat open read 成对用例绑定
- access: POS_ACCESS_EXISTING_KEY + NEG_ACCESS_MISSING_KEY
- stat: POS_STAT_EXISTING_KEY + NEG_STAT_MISSING_KEY
- open: POS_OPEN_EXISTING_KEY + NEG_OPEN_MISSING_KEY
- read: POS_READ_EXISTING_KEY + NEG_READ_MISSING_KEY with errno ENOENT

## 样本到 mode case 映射
- unit(3): UNIT_RINGBUFFER_INITIALSTATE UNIT_RINGBUFFER_FIFOORDER UNIT_RINGBUFFER_CONCURRENT_STRESS
- internal(4): INTERNAL_LAYOUT_SANITY INTERNAL_ALLOC_GUARD INTERNAL_CONCURRENCY_STRESS INTERNAL_SHM_RECLAIM_LONGWINDOW
- integration(4): INT_DEMO_READ_SIMPLE_VISIBILITY INT_DEMO_MAIN_GATING INT_DEMO_ZOMBIE_STRESS INT_DEMO_CRASH_RECOVERY_LONGWINDOW
- scripts(5): SCRIPT_READ_MISS_DIAGNOSTIC SCRIPT_READ_MISS_GATING SCRIPT_READ_MISS_STRESS_10R SCRIPT_RECOVERY_AUTO_LONGWINDOW SCRIPT_BACKPRESSURE_LONGWINDOW
- benchmarks(4): BENCH_BASELINE_SMOKE BENCH_BASELINE_GATING BENCH_PREMERGE_BOTH_X3 BENCH_THESIS_FINAL_X3

## H6.b.1.b.5 实施入口建议
- 先固化四组一致性断言并输出 machine check 键值。
- 再固化 preload budget 高基数 key 跨会话读写三类边界的负例注入。
- 最后接入 benchmark 基线差分闸门与长窗漂移报告。
```

## 结论
- 当前机审快照由 `/tmp/h6b1b5a_decision.out` 给出。
- 本版已消除“命令不可执行/统计口径冲突/样本映射缺失/RC 语义缺失”四类阻塞。
- 可作为 `H6.b.1.b.5` 的直接实施输入。
