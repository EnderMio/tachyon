# LT2 调试实录

这份记录按实际推进顺序重建 LT2 这一轮排查。材料来自 git 提交、`.sisyphus/plans/` 里的历史计划，以及 `.tachyon-validation/longtests/` 留下的现场产物。写法只保留当时看到了什么、据此做了什么判断、改完以后下一轮又出现了什么。

## 先把现场产物读懂

LT2 的产物体系已经独立整理成字典文件，详见 [LT2_ARTIFACT_DICTIONARY.md](/home/ender/Workspace/Tachyon/docs/review/LT2_ARTIFACT_DICTIONARY.md)。

这里先保留三条最重要的阅读原则，后面的时间线都会反复用到：

1. 顶层目录回答“系统最后怎么总结这轮 run”；单 profile 目录回答“这轮 run 实际发生了什么”。
2. 原始日志和原始时间序列优先于压缩摘要；压缩摘要优先于 Markdown 报告。
3. 一旦顶层 `decision.out` 和单 profile 原始证据冲突，优先相信单 profile 目录里的原始文件。

## 2026-03-12：先把长窗证据面搭起来

`7e02fbb` 把 longtest suite 和 LT2 汇总执行脚本放进仓库。到这个时间点，后续调试终于有了可重复的落点：`decision.out`、`status.env`、`matrix_summary.tsv`、`pool_timeseries.csv`、`mechanism_timeseries.csv`、`tail_latency_timeseries.csv` 都开始成体系地产出。更早几笔配套工作也已经就位，包括混合读写场景的数据正确性证据、pool timeseries 采样、H6 mechanism timeseries、W5 matrix wrapper。

这一步带来的直接变化很朴素：之前看长测，经常只能盯着返回码和日志猜；从这里开始，每轮 run 都能留下结构化证据。后面所有关键判断都落在这些文件上。

## 2026-03-13 到 2026-03-16：先修产品路径，目标是把 direct `>SHM` 跑稳

第一批真正改变局面的提交都集中在这几天。

`2cd9eed` 先动了 sync / close / finalize 语义。当时的判断很直接：2 小时 `gt_shm` 长测会持续压 flush、close、publish、reclaim 这几条线，只要 close 和 finalize 还带着隐式时序，任何绿色结果都站不稳。这个提交之后，`FILE_CLOSE` 进入显式确认路径，后台进程（`worker`）侧的成功和失败都开始明确回传，后台“差不多完成”的短路也被收紧。

`6a00e4a` 紧接着把预加载拦截层（`shim`）的等待超时配置暴露出来。`decision.out` 开始记录四个字段：

- `shim_sync_wait_timeout_ms`
- `shim_read_miss_timeout_ms`
- `shim_wait_timeouts_match`
- `shim_wait_timeout_warning`

很快就看到一条持续出现的裂缝：控制面给的是 `30000ms`，READ_MISS 路径常常还在用 `5000ms`。后面多轮 run 都带着这组信号：

- `shim_sync_wait_timeout_ms=30000`
- `shim_read_miss_timeout_ms=5000`
- `shim_wait_timeouts_match=0`

这条裂缝如果不补，长测结论会一直带偏。控制面以为给了 30 秒预算，数据面可能 5 秒就提前退出。

`fd45128` 又把默认 `>SHM` 背压和运行时容量守卫的采样节奏收紧到同一套框架里。再往后，`1089a18` 提升运行时容量守卫的可读性，`72d6a8f` 直接去修 direct `>SHM` 稳定性。到 `72d6a8f` 为止，产品路径的状态有了一个实质变化：后台进程在压力下开始稳定留下队列、回收、压力状态转换这些证据，run 不会一碰到 `>SHM` 就快速塌掉。

这几笔改动做完以后，LT2 才进入“可以认真排查”的阶段。此前如果汇总脚本报 fail，产品和测试外壳到底谁在撒谎都很难分开。

## 2026-03-19：先把汇总脚本收紧，避免继续吞坏证据

`76ed70c` 专门收紧 LT2 汇总脚本对“证据是否齐全”的判定。这个时间点之前，顶层结论过于宽松，只要 run 结束、文件凑齐，很多坏证据也会被汇总成绿色。`76ed70c` 之后，决策文件、数据正确性、压力状态、manifest 这些条件开始成套检查。

这一步当时解决的还只是“少说谎”，还没有解决“怎么识别尾部恢复”这类更细的问题。后面事实证明，LT2 既会报假阳性，也会报假阴性；这一步只先砍掉了假阳性的早期入口。

## 2026-03-29 到 2026-04-03：Seaweed 线越跑越偏，主控制路径切换同时在推进

`b1f8610` 在 2026-03-29 又把 Seaweed 运行时容量守卫的覆盖补了一轮。此时仓库里对 Seaweed 的守卫、清理、运行期容量采样已经越来越严，现场也越来越清楚：Seaweed 这条主验证路径开始主导 LT2 的失败形态。

另一条并行主线是主控制路径切换。`73bcb2c` 在 2026-04-03 落地，把 LT2 的 manifest 主导叠加层、压力状态机、相关集成测试和 `run_lt2_w5_longtest.py` 收到同一条语义线上。架构层面的切换到这里算是完成了，于是下一步自然变成：跑 2 小时 `gt_shm`，看最终结论还能不能站住。

## 2026-04-06 早上：第一轮 2 小时样本 `lt2_gt_shm_pressure_authority_remote_2h_r1`

这轮 run 在历史上最容易误导人。顶层文件先给出一组看上去很漂亮的信号：

- `recommendation=PASS`
- `status=SUCCESS`
- `pressure_terminal_outcome=OPEN`
- `manifest_truth_status=ok`

如果只看 `decision.out` 的顶层摘要，很容易顺手把它记成“第一轮 2h 成功”。真正的问题出现在继续往下翻的时候。

先看 timeout 配置，这轮还带着老裂缝：

- `shim_sync_wait_timeout_ms=30000`
- `shim_read_miss_timeout_ms=5000`
- `shim_wait_timeouts_match=0`

再看 `status.env`，立刻出现第一组硬冲突：

- `PASS_ROUNDS=0`
- `FAIL_ROUNDS=1`
- `CASE_FAILURES=1`
- `LAST_RC=124`

再看 `matrix_summary.tsv`，问题更直白：

- `bench_seq_read_ops_total=0`
- `bench_rand_read_ops_total=0`
- `bench_hot_write_ops_total=0`
- `bench_cold_write_ops_total=0`
- `bench_correctness_summary=status=insufficient_evidence;read_verify_ok_total=0;read_verify_samples_total=0;read_verify_mismatches_total=0;...`
- `original_failure_class=CASE_FAIL`
- `original_failure_stage=single_session_bench`
- `original_failure_rc=124`

最后去看 `round_summary.log`，又补了一锤：

- `POOL_TIMESERIES ... abnormal_state_seen=1`
- `last_state=CORRUPTED`

现场到这里已经足够定性：这轮 run 不能记成功，它是一轮假阳性。根因也能落到汇总脚本上了。旧版汇总逻辑会把 `status=insufficient_evidence;...` 这种结构化字符串当成干净的数据正确性摘要，也没有把 `CASE_FAIL + single_session_bench + rc=124` 抬到顶层硬失败。

这轮 run 还有一层背景信息。当时 Seaweed 线还挂着 frozen 的容量守卫：

- `LT2_SEAWEED_REQUIRED_FREE_BYTES=25769803776`
- `LT2_SEAWEED_RUNTIME_GUARD_THRESHOLD_FREE_BYTES=51539607552`

也就是 admission 看 `24 GiB`，运行时容量守卫看 `48 GiB`。这套门槛后来成了容量改造的出发点。

## 2026-04-06 当天后续：第二轮 2 小时样本 `lt2_gt_shm_pressure_authority_remote_2h_r2`

这轮 run 的价值在于，汇总脚本终于肯把 bench failure 明着说出来。`decision.out` 里直接给出：

- `recommendation=FAIL`
- `status=FAILED`
- `failure_stage=bench_failure_provenance_present`
- `failure_reason=>SHM+read50_write50:single_session_bench_case_fail(rc=124)`

pressure 这边依旧显示 `pressure_terminal_outcome=OPEN`，timeout 裂缝也依旧在：

- `shim_wait_timeouts_match=0`

也就是说，这个时间点汇总脚本已经学会识别一类真实失败，但整个 LT2 还远谈不上闭环。产品、timeout 预算、证据闭合还缠在一起。

## 2026-04-07 到 2026-04-08：沿 Seaweed 方向继续做可缩放容量改造，现场数字开始指向后端本身

当时最容易形成的怀疑是：“frozen 门槛可能写死得太高，主机本身其实够跑，准入检查和运行时容量守卫偏保守。”于是开始做可缩放的容量改造，并连续跑了几轮短测。

`lt2_capacity_policy_smoke_v5_single_root_wait_scaled` 先给出一组很关键的数字：

- `capacity_admission_ok=1`
- `capacity_runtime_safe=0`
- `capacity_blocking_stage=seaweed_runtime_capacity_guard`
- `capacity_blocking_reason=seaweed_runtime_capacity_breach: root=/home/ender/Workspace/.seaweed-extra-volume free_bytes=13230227456 threshold=13326154752 consecutive_samples=2`

这时 runtime threshold 已经从旧的 `48 GiB` 缩到了 `13326154752` bytes，也就是大约 `12.41 GiB`。门槛已经大幅下降，Seaweed 线仍然在 `.seaweed-extra-volume` 上触发 breach。

`lt2_capacity_policy_smoke_v6_single_root_wait_scaled_headroom` 又给出另一类现象：

- `capacity_admission_ok=1`
- `capacity_runtime_safe=1`
- `capacity_blocking_stage=comparable_run`
- `capacity_blocking_reason=pressure_liveness_status=incomplete_evidence`

这说明把容量线放绿以后，下一层立刻暴露出“证据链还没闭合”这个问题。

之后又跑了两轮更接近“清空间后重试”的样本：

- `lt2_capacity_policy_smoke_v7_single_root_wait_scaled_headroom_env_restored`
  - `capacity_runtime_safe=0`
  - `free_bytes=12911837184`
  - `threshold=13326154752`
- `lt2_capacity_policy_smoke_v8_single_root_wait_scaled_headroom_after_bun_cache_cleanup`
  - `capacity_runtime_safe=0`
  - `free_bytes=12795248640`
  - `threshold=13326154752`

到这里，现场已经很清楚了：问题的重心正在从“固定门槛写得高不高”转到“Seaweed 的 volume 行为会不会反客为主”。容量模型已经缩放过，Seaweed 线依旧反复被 `.seaweed-extra-volume` 占用拖住。

## 2026-04-08：第三轮 2 小时样本 `lt2_gt_shm_pressure_authority_2h_r3`

这轮 run 暴露的是另一类缺口。`decision.out` 给出：

- `recommendation=FAIL`
- `status=FAILED`
- `pressure_liveness_status=incomplete_evidence`
- `manifest_truth_status=incomplete_evidence`
- `pressure_liveness_summary=>SHM+read50_write50:pressure_evidence_incomplete(decision_present=0)`
- `manifest_truth_summary=>SHM+read50_write50:incomplete_evidence(decision_present=0,decision_evidence_status=MISSING_DECISION,samples=NA,summary=MISSING_DECISION)`

timeout 裂缝也还在：

- `shim_sync_wait_timeout_ms=30000`
- `shim_read_miss_timeout_ms=5000`
- `shim_wait_timeouts_match=0`

这轮 run 的含义很明确：即便主控制路径切换已经落地，2 小时主验证路径依旧会出现证据链没闭合的情况。此时 LT2 的状态可以概括成一句话：产品链路已经比早期稳定很多，汇总脚本也更严格了，但最终结论还缺最后几块锁扣。

## 2026-04-09：决定把 LT2 主线从 Seaweed 上拔下来

走到这个时间点，现场判断已经转向更换后端。LT2 的真实目标是把 Tachyon 在本地 S3 替身上的 `>SHM` 行为测清楚；Seaweed 的 volume 扩张、vacuum、extra volume 占用继续绑在主线里，只会让长测越跑越像后端容量试验。

`8965731` 就是在这个背景下落地的。这个提交把 LT2 的编排逻辑改成“后端无关”的写法，并把主线后端切到 LocalStack。diff 上能直接看到几件关键事：

- 新增 `tests/scripts/cleanup_backend_s3.py`
- 新增 `tests/scripts/ensure_localstack_s3.py`
- `tests/scripts/run_lt2_w5_longtest.py` 大幅重写
- Seaweed 专有 cleanup 退出主线路径

从这一步开始，主线长测的语义终于收回到“测 Tachyon + 本地 S3 后端”这件事上，Seaweed 的内部 volume 行为退出了最终结论的主导位置。

## 2026-04-09 白天：`lt2_localstack_smoke` 先跑通，马上暴露 timeout 预算还没闭合

切到 LocalStack 后，第一轮短测很快就跑通了。`lt2_localstack_smoke` 的顶层结果是：

- `recommendation=PASS`
- `status=SUCCESS`
- `pressure_terminal_outcome=OPEN`
- `capacity_runtime_safe=1`
- `capacity_comparable_run_ok=1`

但同一份 `decision.out` 里还挂着旧裂缝：

- `shim_wait_timeouts_match=0`

这轮 run 的现场结论很简单：更换后端的方向是对的，主线已经可以在 LocalStack 上稳定跑出 `gt_shm` 短测；timeout 契约还没有完全闭合。

## 2026-04-09 白天后续：`lt2_localstack_smoke_fix1` 把 timeout 预算对齐

下一轮 `lt2_localstack_smoke_fix1` 继续走同一条验证路径，结果仍然是绿色，同时多出一条关键变化：

- `shim_wait_timeouts_match=1`
- `pressure_terminal_outcome=OPEN`
- `capacity_runtime_safe=1`
- `capacity_comparable_run_ok=1`

到这里，之前一直悬着的 30 秒 vs 5 秒裂缝终于补上了。长测控制面和 READ_MISS 路径开始共享同一组 wait budget。后面只剩一个更细的问题：terminal `OPEN` 在采样尾部怎么判。

## 2026-04-09 晚上：`lt2_localstack_smoke_rerun` 变红，问题落在尾部判定

这轮 rerun 一开始看上去很像回归。`decision.out` 给出：

- `recommendation=FAIL`
- `status=FAILED`
- `pressure_liveness_status=regressed`
- `pressure_terminal_outcome=UNBOUNDED`
- `failure_stage=pressure_liveness_regression`
- `failure_reason=>SHM+read50_write50:unbounded_throttled_without_terminal_outcome(enter_total=41;exit_total=40;last_gate_state=THROTTLED)`

如果只看这几行，第一反应很容易落到“产品又卡死了”。继续翻现场产物，味道开始不对。

`matrix_summary.tsv` 里同时存在下面这组数据：

- `mechanism_sample_count=41`
- `bench_mixed_read_verify_samples_total=610`
- `bench_mixed_read_verify_mismatches_total=0`
- `backpressure_enter_throttled_total_max=41`
- `backpressure_exit_throttled_total_max=40`
- `backpressure_wait_timeout_total_max=0`
- `last_gate_state=THROTTLED`

这组数说明 run 在持续施压，也确实留下了压力证据；真正缺的是最后一跳恢复信号。于是开始去翻后台进程日志的尾部。`single_session_worker.log` 的最后一段给出了关键现场：

- `93109:[Worker][PressureAuthority] event=terminal_open ... terminal_outcome=OPEN episode_id=28`
- `93110:[Worker][Backpressure] event=notify_open ... gate_state=OPEN`

这两个事件发生在最后一次 bench sample 之后。汇总脚本看到的最后状态停在 `enter_total=41 / exit_total=40 / last_gate_state=THROTTLED`，后台进程的真实最终状态已经继续走到了 `OPEN`。

当时的判断就落在这里：这轮红灯更像一次“尾部采样停早了”的误判，核心问题是汇总脚本没有把“样本停止以后出现的 terminal open”接进最终结论。

## 2026-04-10：`7334c35` 修掉尾部 `OPEN` 判定

`7334c35` 就是围绕这个问题下刀的。提交说明写得很克制，改动本身很关键。

第一，`run_lt2_w5_longtest.py` 开始默认对齐 `shim` 的等待预算。`resolve_shim_wait_config(...)` 会在 read-miss timeout 没有显式设置时，把它自动对齐到有效的 sync wait timeout。这个改动把前面那条老裂缝彻底关掉。

第二，汇总脚本新增了对后台进程日志尾部的额外扫描。核心 helper 是 `scan_pressure_authority_terminal_open_after_sample(...)`。它专门去找“最后一次 bench sample 之后，后台进程有没有发出 `terminal_outcome=OPEN` / `notify_open gate_state=OPEN`，并且后面没有新的 `enter_throttled`”。

第三，压力是否恢复正常的分类逻辑开始接受这类尾部证据。只要 bench 采样停在 `THROTTLED`，同时尾部日志里能找到 terminal `OPEN`，汇总脚本就把 terminal outcome 记成 `OPEN`，不再硬判成 `UNBOUNDED`。

这一步一旦补上，前一晚那轮 rerun 的红灯也就解释通了：后台进程日志尾部已经出现产品恢复，剩下的缺口落在汇总脚本对尾部恢复的识别。

## 2026-04-10：再把测试结构拆开，short contract 和 live acceptance 分家

同一天还做了另一个会影响审计口径的动作：把 historical gate 和真正的 2 小时 live acceptance 拆开。

当时已经很清楚，`120s * repeat 5` 这种结构更适合做 short contract gate，不适合继续扮演主 acceptance。于是 worktree 里出现了新的 wrapper split：

- `tests/scripts/run_lt2_historical_gate.sh`
- `tests/scripts/run_lt2_acceptance_live.sh`

这一步的意义很实际。后面的 2 小时结果对应的是一条单独的 live 验证路径：

- `profile_scope=gt_shm`
- `mixed_read_pcts=50`
- `gt_shm_ratio_pct=150`
- `bp_wait_timeout_ms=30000`
- `profile_target_sec=7200`

参数含义也很直白。pool size 是 `1073741824` bytes，`gt_shm_ratio_pct=150`，于是目标 workload 是：

```text
selected_target_bytes = 1073741824 * 150 / 100 = 1610612736
```

也就是 1.5 GiB workload 去压 1 GiB pool，从起点就进入 `>SHM` 场景。

## 2026-04-10：最终 live run `lt2_acceptance_live_r1`

这轮 run 是当前这条时间线上的第一个真实 2 小时通过样本。`decision.out` 顶层给出的结果是：

- `recommendation=PASS`
- `status=SUCCESS`
- `profile_scope=gt_shm`
- `pressure_terminal_outcome=OPEN`
- `manifest_truth_status=ok`
- `shim_wait_timeouts_match=1`
- `LT2_BACKEND_KIND=localstack_s3`
- `LT2_CAPACITY_MODEL_VERSION=lt2_capacity_v1`
- `LT2_CAPACITY_RUNTIME_SAFE=1`
- `LT2_CAPACITY_COMPARABLE_RUN_OK=1`

先看容量线。这轮 run 的规划值和运行时容量守卫是完全说得通的：

- `LT2_CAPACITY_SELECTED_TARGET_BYTES=1610612736`
- `LT2_CAPACITY_PUBLISHED_BUDGET_BYTES=2147483648`
- `LT2_CAPACITY_TRANSIENT_STAGE_WINDOW_BYTES=335544320`
- `LT2_CAPACITY_BACKEND_ALLOCATION_QUANTUM_BYTES=1073741824`
- `LT2_CAPACITY_PLANNED_PEAK_EXTRA_BYTES=3556769792`
- `LT2_CAPACITY_HOST_RESERVE_BYTES=13326154752`
- `LT2_CAPACITY_ADMISSION_REQUIRED_FREE_BYTES=16882924544`
- `LT2_RUNTIME_GUARD_THRESHOLD_FREE_BYTES=13326154752`
- `LT2_RUNTIME_GUARD_MIN_FREE_BYTES=62749208576`
- `LT2_RUNTIME_GUARD_LAST_FREE_BYTES=65965645824`
- `LT2_RUNTIME_GUARD_TRIPPED=0`

这组数字说明 run 全程都远离 runtime capacity trip line。这轮绿色和侥幸擦线无关。

再看压力证据，这轮的样子和 2026-04-06 那个假阳性完全不一样：

- `pressure_gate_throttled_count_max=1130`
- `pressure_backpressure_enter_throttled_total_max=843`
- `pressure_backpressure_exit_throttled_total_max=843`
- `pressure_backpressure_wait_wakeup_total_max=843`
- `pressure_backpressure_wait_timeout_total_max=0`
- `pressure_queue_pending_max=140`
- `pressure_queue_inflight_max=10`

再看数据正确性和机制侧采样：

- `bench_mixed_read_verify_samples_total=14255`
- `bench_mixed_read_verify_mismatches_total=0`
- `mechanism_sample_count=837`
- `max_read_miss_total=355553`
- `max_range_get_requests=71099`
- `round_summary.log` 里的 `last_gate_state=OPEN`

这一轮的 `>SHM` 压力是真正被跑足了，读校验也真实发生了，后台进程最终状态收到了 `OPEN`。和 2026-04-06 那轮“顶层 PASS、底层全空”的模式完全不同。

这轮 run 还有一条需要留档的审计事实：它带着 dirty worktree 运行。产物里记录了：

- `git_commit=7334c358f5b83b81d389ca5e4c67da6a1a2afa32`
- `git_status_short_nonempty=1`

`git_status_short.txt` 里能看到当时 worktree 还是脏的，wrapper split 相关文件还没有全部提交。也就是说，产品路径与尾部 `OPEN` 判定的核心闭环已经落在提交链上，最终 acceptance wrapper 的精确执行方式还带着 dirty worktree 上的拆分。

## 通过以后：产物复核又抓到一个摘要层 bug

2 小时 PASS 拿到以后，继续审产物时又发现一处 summary bug。`matrix_summary.json` 里写的是：

- `planned_profiles=1`
- `executed_profiles=1`
- `successful_profiles=1`

但顶层 `summary.json` / `report.md` 却写成：

- `profile_count=2`
- `successful_profiles=1 / 2`

根因后来定位得很清楚：`runs/latest` 是指向真实 run 目录的 symlink，`observed_profile_count(...)` 只判断了 `child.is_dir()`，于是把真实目录和 `latest` alias 都算进去了。这个 bug 不改会污染报告口径，所以后续已经在 `tests/scripts/run_lt2_w5_longtest.py` 里修掉，并补了 `tests/scripts/test_run_lt2_w5_longtest.py`。

这处 bug 不影响 `lt2_acceptance_live_r1` 的真实性。它影响的是 profile 计数摘要，不影响最终结论的核心证据链。

## 截至 2026-04-10 的现场结论

这轮 LT2 调试最后拆成了三条线，并且三条线都在现场留下了足够证据。

第一条是产品线。`2cd9eed` 到 `72d6a8f` 这一串改动把 sync / close / finalize / direct `>SHM` 路径修到了能长期承压的状态。

第二条是汇总脚本这条线。`76ed70c` 先堵了假阳性的入口，`7334c35` 再补上尾部 `OPEN` 的最后一跳，于是汇总脚本既不会把空心 run 算成成功，也不会把尾部恢复误报成 `UNBOUNDED`。

第三条是后端这条线。可缩放容量改造说明旧 frozen `24 GiB / 48 GiB` 常量门槛确实过硬；紧接着 v5 到 v8 的 Seaweed 短测又把另一件事说得很透：即便门槛已经缩放，Seaweed 的 volume 行为仍然会持续占用 LT2 主线。`8965731` 把主线切到后端无关写法加 LocalStack 以后，LT2 才重新回到“测 Tachyon 在本地 S3 环境里的 `>SHM` 行为”这条主问题上。

因此，仓库里 2026-04-06 那轮 `lt2_gt_shm_pressure_authority_remote_2h_r1` 只能记作历史假阳性；2026-04-10 的 `lt2_acceptance_live_r1` 才是第一轮真实有效的 2 小时 `gt_shm` LT2 通过样本。
