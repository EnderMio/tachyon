# PROJECT_STATUS

更新时间: 2026-03-09 17:52 CST
状态: YELLOW（`H6.b.2.b.0` 已通过 Worker+Validator 双重验收并给出 `H6B20_RECOMMENDATION=READY_FOR_H6B2_C`；长窗 `sink/heartbeat/watchdog` 契约已固化；当前功能入口切换为 `H6.b.2.c`，随后进入 `H6.b.2.b -> H6.b.2.d`；`H6.b.2` 终局解锁结论未出，Phase G 继续冻结）

## 1. 当前结论
- `READ_MISS rollback` 主链路通过，非沙盒 `gating single + gating stress` 已稳定通过。
- 并发污染治理已从 SHM/PID 层扩展到对象层，测试可信度显著提升。
- `run_cfitsio_test.sh` 已完成 B1/B2 验收：RUN_ID/SHM 隔离、WORKER_PID 精确回收、`bash -n` 与真实运行 marker 证据齐全。
- B3（状态回填与证据固化）已完成，Phase B 已正式收口。
- 当前可将 `main@591456c` 作为“基线之上的稳定推进点”。
- Phase C 已完成：C1/C2 诊断与 MVP 方案已形成，结论为“当前未具备自适应背压，仅存在 OOM 后被动阻塞雏形”。
- Phase D 已完成：D1 缺口诊断 + D2 单一方案定稿均已验收，已形成可执行的 P1~P4 实施切分与验收基线。
- Phase E 已完成 E1（P1 锁基础设施）：`PerFileRWLock` 结构、RAII guard、超时接口、SHM 初始化均已落地且编译通过，默认回退路径保持开启（未接入业务语义）。
- Phase E 已完成 E2（P2 Shim 路径接入）：`open/truncate`、`fwrite/fread`、`fsync/fclose` 已接入 Per-File 锁，`meta_offset` 统一解析链路落地，超时与锁顺序保护已加入且编译通过。
- Phase E 已完成 E3（P3 Worker + Recover 路径接入）：`upload_file_to_s3`、`FSYNC/FILE_CLOSE`、`recover-orphans` 已接入 Per-File 写锁；网络调用前加入 `allocator_lock` 检查，锁失败语义在 Worker/Recover 间统一。
- Phase E 已完成 E4（P4 CRC32 挂点与回归）：Shim 写后 CRC32 刷新、Worker/Recover 上传前 CRC32 复核、`EILSEQ` 失配语义对齐、`test_crc32_guard.sh` 最小回归脚本均已落地并给出通过证据。
- Proposal 5.2（文件级并发锁 + CRC32）工程化闭环已完成，下一阶段切换至 Proposal 5.1（自适应背压）工程化。
- Phase F 已完成 F1（M1 水位观测与门控元数据）：`SuperBlock` 背压字段、默认 no-op 初始化、统一快照读取接口与 stats marker 均已落地并通过最小验证。
- Phase F 已完成 F2（M2 Shim 写路径背压原型）：`shim_fwrite` 写循环已接入门控等待与 `ETIMEDOUT` 失败语义，Shim marker 覆盖 `enter_throttled/exit_throttled/timeout/config`，默认 `gate_state=DISABLED` 维持 no-op 兼容。
- Phase F 的 F3（M3 Worker 消费侧唤醒链路）已完成收口（`F3.2 -> F3.3 -> F3.4` 全部通过），运行态 `notify_open + enter_throttled + timeout|wakeup` 同轮闭环证据已稳定复现。
- 经人工指令确认：`.centaur*`、`CODE_MAP.md`、`LESSONS.md` 属会话易变文件，不再纳入 F3 阻塞判定，也不得作为“清理目标”下发给 Worker。
- 调度策略保持“停止清理易变文件，静态分析先行”，F3 路径已按 `F3.2 -> F3.3 -> F3.4` 顺序完成收口。
- `src/worker/s3_worker.cpp` 当前规模约 `3099` 行（约 `115 KB`），已判定达到可维护性红线；采用“条件触发拆分”策略：先完成 F1~F3 稳定背压语义，再启动 Phase G 分步拆分。
- `H6.b.2.1` 已完成验收：单会话观测链路已补齐，`single_session_soak` 短窗补证恢复非零样本（锁等待 `81`、benchmark `9`），并已将 canonical 机审文件回刷到最新补丁结果；当前结论为 `H6B21_RECOMMENDATION=READY_FOR_H6B2_PRE`。
- `H6.b.2.pre` 已由 Supervisor 基于 `/tmp/h6b2pre_*` 证据人工验收通过：`decision.out` 10 键齐全、`schema_check` 为 `SCHEMA_PASS=1`、4 个 lane 的 `window/decision/metrics/status` 四件套齐全，最终结论为 `H6B2PRE_RECOMMENDATION=READY_FOR_H6B2_A`。
- `H6.b.2.pre` 的 `retry_sensitivity` 语义已收敛：在 `single_session_soak` 中只验证 runtime surface / wiring（`[Recover][CommitRetry] ... source=env` 参数落盘），真正的 commit-retry 行为性验证后移到 `H6.b.2.c`，避免在 preflight 混入故障注入语义。
- `H6.b.2.b.0` 已完成验收：`run_h6b2_10h_window.sh` 与新增 `tests/scripts/h6b2_watchdog.sh` 已补齐固定 `run_dir`、`stdout/stderr/trace/heartbeat/status` 最小产物集合、`/dev/null` sink preflight 与文件驱动 watchdog；提权正向 smoke 命中 `RUN_RC=0`、`ARTIFACT_READY=1`、`WATCHDOG_STATE_AT_SAMPLE=HEALTHY_RUNNING`，负向 `/dev/null` sink preflight`RC=65`；Validator 判定该轮可放行为 `READY_FOR_H6B2_C`。
- `H6.b.2.b.0` 的沙箱内 `shm_open failed: Permission denied` 已被归类为执行面约束：同一 smoke 在提权执行面复跑 `RC=0`，说明阻塞来源是 `/dev/shm` 权限而非脚本护栏缺陷；后续 `H6.b.2.c/H6.b.2.b` 若复用该入口，仍需优先区分 `BLOCKED_ENV` 与功能阻塞。
- 用户在当前 TASK 之外自行推进并提交了 `a6de142`（延后 shim CRC 刷新至 flush 路径）与 `3b56a70`（将 BACKGROUND MPU 上传收敛到显式同步屏障）；Worker 报告显示 `256MiB` workload 已不再出现 `benchmark: Connection timed out`。由于本轮跳过独立 Validator，该组代码变更暂记为“已提交、待后续回归抽查”的侧向收益，不改变 `H6.b.2` 主线门禁结论。
- 已审阅用户提供的 `/tmp/h6b2_prep_20260308_192329_2646051` 草案目录；其中 `lane_plan.csv` 作为时长唯一事实源、对象存储可达性 preflight、per-lane quartet 产物、`decision_keys.allowlist`、`THRESHOLD_PROFILE_ID` 与 `BLOCKED_ENV` 回流模板等要点，已被吸收进 `H6.b.2.pre / H6.b.2.b` 当前调度口径。
- F3.2 已完成静态分析验收：已确认 `notify_open` 缺失的首要风险为“Shim/Worker 双写 gate_state + marker 语义不统一”，并沉淀出最小修复建议（skip 原因可观测 + Shim 补齐统一 `notify_open` marker + 配置边界校验）。
- F3.3.a 已通过：复现命令已固化，连续 3 轮均稳定观测到 `event=enter_throttled + event=timeout`，且命令层面无 `Bad file descriptor`/`SyntaxError`。
- F3.3.b 已通过：已在同轮补齐 `event=notify_open + event=enter_throttled + event=timeout`，并提供 `used_pages: >=high -> <low` 穿越证据。
- F3.4 已通过：复验轮次命中 `notify_open + enter_throttled + timeout`，并补齐 `used_pages >= high` 与 `< low` 阈值穿越、`__WRITE_RC`/`__STATS_RC`、`[Stats][Backpressure]` 全套证据。
- F4 已通过：`tests/scripts/test_backpressure_guard.sh` 已落地并通过 `bash -n` + 实跑复验，稳定输出 `__BP_TRIGGER_OK=1`、`__BP_RELEASE_OK=1`、`__BP_TIMEOUT_OK=1`、`__BP_CMD_RC=0`，背压“触发/解除/超时”证据链已脚本化固化。
- Phase F（Proposal 5.1 自适应背压工程化）已完成，Phase G 启动门槛已解除。
- G0 首轮核验曾驳回（4/6 失败），G0.1/G0.2 已分别收敛 `read_miss` 与 `recovery_auto` 的唯一主根因并完成最小补丁落地。
- G0.3 已完成补丁落地与局部回归：`gating single`、`recovery_auto` 普通分支、`RECOVERY_AUTO_CLEANUP_S3=1 recovery_auto` 均 `RC=0` 且关键 marker 齐全。
- G0.4 已完成最终放行复核：改动范围归因一致，G0 全矩阵 6 条命令均 `RC=0`，关键 PASS marker 齐全。
- G0 阶段结论：Phase G 启动门槛已达成，但在“低延迟/长尾”新要求下，G1~G3 改为受门禁约束推进。
- 新增决策：将“Per-File Lock 长尾延迟收敛”提升为 P0（Phase H），先建立 SLO/观测/门禁，再解除 G1~G3 阻塞。
- Phase H 的 H0 已完成验收：长尾 SLO、统一 marker/schema、H1 最小改动边界已形成并通过 Validator 复核；当前切换至 H1 实施阶段。
- H1.2 当前仍未通过 5 轮稳定性门槛；H1.2.b 产出的 `DD_PID` 回收补丁在 H1.2.c 中仅消除锁超时信号，但未恢复稳定通过。
- H1.2.c 验收已被 Validator 驳回：5 轮结果仅 `2/5` 通过，失败轮核心信号转为 `recover-orphans summary: recovered=0, failed=1` 与 `[RECOVER_ORPHAN_PRECHECK][CRC32] MISMATCH`。
- H1.2.d 已通过：唯一主根因收敛为“`shim_fwrite` 写入中断窗口导致 CRC 元数据可能保留旧 `VALID` 快照”。
- H1.2.e 功能口径已通过（5/5 `PASS`，`recovered=1, failed=0`）；该轮边界驳回项已在 H1.2.e.1 中收敛（脚本零差异、改单因子合规）。
- H1.2.e.1 验收被驳回：边界证据通过，但最终组 5 轮中出现 1 轮 `Failed to acquire per-file lock for commit: Connection timed out`，未满足“5/5 全绿”门禁；Validator 提权同快照可复验 5/5 通过，判定存在环境/时序敏感的间歇性风险。
- H1.2.e.2 调度策略已升级为“根因闭环三步”：先做 A/B/C 对照复验（因果分离），再补锁路径可观测埋点，最后输出唯一根因与修复入口决策；不再将“单次 5/20 轮通过率”作为单一放行依据。
- H1.2.e.2.a 已通过 A/B/C 三组 20 轮对照并完成唯一归因：B 组（仅加 `DD_PID TERM+wait` 屏障）`20/20`、`lock_timeout=0`，显著优于 A 组 `18/20` 与 C 组 `15/20`，当前主根因为“测试并发窗口”。
- H1.2.e.2.b 已通过：Worker/Recover `recover-orphans commit` 锁路径 `obs_v1` 字段已补齐 `meta_offset/owner_session/lock_epoch/wait_ms/timeout`，并在最小样本中命中“等待+成功+timeout”三路径证据。
- H1.2.e.2.c 已通过：基于 e.2.a/e.2.b 证据输出唯一根因判定“测试脚本并发窗口主因”，修复入口明确切换到 H2（先脚本侧收敛，再回到 H1.3 边界兼容证据）。
- H2 已放行：`tests/scripts/test_recovery_auto.sh` 已落地 `dd` 屏障 + marker + fail-fast，提权执行面 20 轮回归 `__CMD_RC=0` 且坏信号 0 命中；按人工澄清口径“Step3 允许在 Step1 基线上新增 `tests/scripts/test_recovery_auto.sh`”判定通过。
- H1.3.b 已通过：`src/shim/shim.cpp`“写前失效 CRC 元数据、写后发布 CRC 元数据”补丁完成基线/静态/构建/CRC 护栏/5 轮烟测验证，且已完成单文件原子提交（`dc3ef20`）。
- Phase H 的 H1 已完成收口：观测埋点与兼容证据已闭环，执行入口切换到 H3（recover commit 路径有限重试 + 退避）。
- H3 首轮验收被驳回：功能回归与构建均通过，但 `H3.a` 兼容证据缺口仍存在（`[Upload][FSYNC]=0`、`[Stats]=0`、`obs_v1=0`），当前转入 H3.a 采集口径诊断分支。
- H3.a.1 诊断链已完成（`H3.a.1.a -> H3.a.1.b.2` 全部通过），唯一归因已固定为 `ROOT_CAUSE=ENV_BLOCKED`。
- H3.a.2.a 已通过：三阶段 `/dev/shm` 快照 + worker 运行态 SHM 证据 + marker 扫描齐全，判定矩阵唯一命中 `MATRIX_STATS_VIEW_DRIFT=1`，决策为 `H3A2A_DECISION=READY_FOR_H3A2B`。
- H3.a.2.b 已完成流程验收：证据完整（`H3A2B_EVIDENCE_COMPLETE=1`）且决策唯一（`H3A2B_DECISION=BLOCKED_ENV`），阻塞子因为 `H3A2B_SUBCAUSE=ALIGNED_STATS_FAILED`；对齐/默认 `stats` 路径均报 `Invalid Shared Memory Magic`，marker 三件套仍未形成命中闭环。
- H3.a.2.c 已完成同轮闭环运行验证：`H3A2C_EVIDENCE_COMPLETE=1`、`H3A2C_ROOT_CAUSE=FORMAT_ENTRY_MISSING`、`H3A2C_PATCH_APPLIED=1`、`H3A2C_DECISION=READY_FOR_H3B`，且 aligned/default `stats` 均 `RC=0`，`Invalid Shared Memory Magic` 在 aligned 路径已清除。
- `H3.a.2.d` 已通过：hunk 归属映射完整且唯一（4/4），`H3A2D_EVIDENCE_COMPLETE=1`、`H3A2D_HUNK_MAP_UNIQUE=1`、`H3A2D_AUDIT_SEALED=1`，并复验 `__H3A2D_STATS_ALIGNED_RC=0`、`__H3A2D_STATS_DEFAULT_RC=0`、`__H3A2D_ALIGNED_MAGIC_CLEARED=1`。
- 封板结论：`H3A2D_RELEASE_DECISION=READY_FOR_H3B`，模板字段为 `PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`RELEASE_DECISION=SEALED_BLOCKED`，满足“未提交但已封板”流程约束。
- `H3.b` 已通过：本轮在“无新增业务代码改动”前提下完成 20 轮收敛复验（`H3B_TOTAL_ROUNDS=20`、`H3B_PASS_ROUNDS=20`、`H3B_FAIL_ROUNDS=0`），并确认 `recover commit` 重试语义满足“仅 `ETIMEDOUT` 触发”（`H3B_ETIMEDOUT_RETRY_ONLY=1`），阶段决策为 `H3B_RELEASE_DECISION=READY_FOR_H4`。
- `H4` 已通过：`timeout/lease` 参数复核后将 Worker/Recover 双侧 `kPerFileLockTimeoutNs` 与 `kPerFileWriteLeaseNs` 对齐到 `500ms`，20 轮回归 `PASS=20/20`，`H4_TIMEOUT_HITS_COMMIT=0`、`H4_TIMEOUT_HITS_PRECHECK=0`，并保持 `H4_ETIMEDOUT_RETRY_ONLY_PRESERVED=1`，阶段决策 `H4_RELEASE_DECISION=READY_FOR_H5`。
- `S3Factory` 当前为事实弃用状态（仓内无调用点，Worker/Recover 已各自使用 `*_from_config` 构造 S3 client）；已登记为未来工程债任务 `K1`，待 H2~H5 门禁后处理。
- `H5.g.1` 已完成收口：提交优先路径通过并形成原子提交 `f7ad573c43429858cdd8d4fa95fcf887b5e1d980`，`CARRYOVER_FILES` 清零。
- 根据人工指令新增并行试点：`H5.i`（形式化规格 + 模型检查 PoC）已完成并通过 Validator，形成原子提交 `c77df15f5d87329268787c6bb889ffe023cfdb41`；该试点为证据增强项，不替代 `H5.h`。
- `H5.h` 已完成并通过 Validator：提交 `75914a1be9c8368a76afc2787b57809312fc0b76`，`H5H_TOTAL_FINDINGS=8`、`H5H_P0_COUNT=2`、`H5H_RECOMMENDATION=BLOCK_H6`。
- `H5.l` 已完成并通过 Validator：提交 `ea8343b6f450b120c9cb1388b681bfccb95192c7`，`__H5L_RUN_RC=0`、`__STRESS_PASS=10`、`__STRESS_FAIL=0`、逐轮 `__STRESS_ROUND_<N>_MARKER_OK=1`。
- `H6.b.1.b.0` 已完成验收（`WINDOW_DURATION_SEC=624`、`H6B1B0_RECOMMENDATION=KEEP_BLOCKED`），唯一阻塞子因为 `PIPELINE_UNSTABLE_UNDER_ESCALATED_WINDOW`。
- `H6.b.1.b.1` 已按人类闸门废弃（原因：纯诊断型任务不再允许，必须同轮消解 BUG）。
- `H6.b.1.b.4.a` 已通过验收并收敛“真实缺失对象在 `access/stat` 上假阳性可见”问题，决策为 `H6B1B4A_RECOMMENDATION=READY_FOR_H6B1B`。
- `H6.b.1.b.5.e` 已通过 Worker+Validator 双重验收：执行模型分流、本地产物默认回收、`ENOSPC->BLOCKED_ENV` 分类与 smoke 复验证据齐全，并满足 `SEALED_BLOCKED` 回填一致性规则。
- `H6.b.1.b` 已完成并按人类闸门接受“跳过修复后 1h 复跑”；当前执行入口切换为 `H6.b.2.0`（先补强 10h 统计/benchmark，再直接夜间 10h 无人值守运行）；`H6` 仍未完成，`G1/G2/G3` 继续冻结。
- `wait_ms` 相关问题已区分为两类并形成闭环：采样口径问题（recover_stats 无 `wait_ms` 字段）与真实锁竞争问题（`file_close_precheck` 连续 `wait_ms=500 timeout=1`）；两类问题均有补丁与提权短测证据，长窗稳定性仍待 10h 终局验证。

## 2. 基线与版本锚点
- 不可变基线 Tag: `v0.5.0-read-miss-stable`
- Tag 指向提交: `cfeb740488df4480d01b9df6cf8c27ce880685de`
- 当前主线提交: `ea8343b test: enforce per-round marker checks in rollback stress`

## 3. 已完成里程碑
- READ_MISS 测试体系收口：
  - `gating single` 通过（核心 markers 齐全）。
  - `gating stress` 通过（`PASS=5, FAIL=0, SKIP=0`）。
- 并发隔离（测试基础设施）：
  - SHM 隔离：`TACHYON_SHM_NAME` 按 `RUN_ID` 唯一化。
  - 进程隔离：移除全局 `pkill`，改为 `WORKER_PID` 精确回收。
  - 对象隔离：`TARGET_FILE` 按 `RUN_ID` 唯一化，避免并发共享 key。
- 对象生命周期治理：
  - `RECOVERY_AUTO_CLEANUP_S3` 开关已落地（`0/1`）。
  - 在 `RECOVERY_AUTO_CLEANUP_S3=1` 下，对象删除后 `head-object` 返回 404，验证通过。

## 4. 最新非沙盒验证证据
- `tests/scripts/test_read_miss_rollback.sh`:
  - `RC=0`
  - `__FIRST_READ_FAILED=1`
  - `__GREP_OK=1`
  - `__CMP_OK=1`
- `tests/scripts/test_read_miss_rollback_stress.sh`:
  - `RC=0`
  - `__STRESS_PASS=10`
  - `__STRESS_FAIL=0`
  - `__STRESS_SKIP=0`
  - `__STRESS_ROUND_<N>_MARKER_OK=1`（`N=1..10`）
- `tests/scripts/test_recovery_auto.sh`:
  - 单次运行 `RC=0`，`[Recovery-Auto] PASS`
  - 并发 A/B 运行均 `RC=0`，`__SHM_NAME` 不同，`__TARGET_FILE` 不同
  - 清理开关 `RECOVERY_AUTO_CLEANUP_S3=1`：对象清理成功，`head-object` 404
- `run_cfitsio_test.sh`:
  - `__BASH_N_RC=0`
  - `__RUN_ID=20260228_164022_348794_1326`
  - `__SHM_NAME=tachyon_shm_pool_20260228_164022_348794_1326`
  - `[CFITSIO-Test] PASS`
  - `__CMD_RC=0`

## 5. 当前风险面
- 外部依赖风险：S3/SeaweedFS 可用性波动仍可能造成测试时延与偶发失败。
- 覆盖范围风险：并发隔离已覆盖 read_miss/recovery_auto，其他脚本需按同标准继续审计。
- 流程风险：若非沙盒准则被绕过，结论可信度会下降。
- 演进风险：已确认“自适应背压”缺口（OOM 后阻塞、RingBuffer busy-retry、flush 队列无水位反馈），若不补齐会持续放大长尾延迟与抖动。
- 性能风险：当前 Shim 写后采用“整文件 CRC32 快照重算”策略，写放大与大文件延迟风险上升，需要在后续阶段评估增量 CRC 或批处理刷新策略。
- 回归风险：现有 CRC 回归脚本已覆盖“通过 + 失配快失败”主干场景，但尚未覆盖高并发多文件交叉写入下的 CRC 元数据竞争。
- 可维护性风险：`s3_worker.cpp` 职责过载（上传管线/缓存策略/read-miss/主循环耦合于单文件），继续在 F2/F3 期间叠加改动会放大冲突与回归定位成本。
- 复验环境风险：背压验证依赖真实 `/dev/shm`；未提权环境可能触发 `shm_open failed: Permission denied` 并造成假阴性。
- 稳定性风险：`H4` 参数窗口（`timeout/lease=500ms`）已收敛，但 `H6` 长窗审计尚未完成，`ETIMEDOUT` 仍需持续监控。
- 规格偏差风险：若不先做最小形式化试点，后续 `H6/G1` 期间仍可能出现“脚本全绿但协议层语义漂移”未被及时识别的问题。
- 测试质量风险：若在未完成测试代码断言与并发窗口审查前直接进入 `H6`，可能把“测试缺陷”误判为“系统不稳定”或反向漏检真实退化。
- 指标风险：`obs_v1` 字段已补齐，但尚缺 H4/H5 后的分位统计基线（`retry_success_rate`、`timeout_rate`）长期样本。
- 调度流程风险：若将会话易变文件误判为“越界脏文件”并强制清理，会引入无效扰动并偏离主目标；已明确这类文件仅观测、不清理、不作为 F3 阻塞条件。
- 时间窗风险：当前审计窗口已调整为 `10 小时`；窗口缩短后需结合 `PASS/FAIL/timeout/retry` 多指标联合判定，避免单一 marker 误判。
- 当前回归风险：主链路脚本已恢复全绿，剩余风险集中在锁竞争长尾波动与大文件 CRC32 写放大。
- 当前阻塞风险：H1/H2/H3/H4 与 `H5.j/H5.k/H5.l` 已收口；当前阻塞集中在 `H6` 稳定性窗口尚未完成，导致 G1/G2/G3 继续冻结。
- 审计延续风险：当前为 `ANNOTATED_SEAL` 形态且尚未拆分提交，若后续继续叠加同文件改动，审计复杂度会再次上升。
- 代码卫生风险：`src/core/s3_factory.hpp` 处于无调用状态，若长期保留且不标注语义，可能造成配置口径漂移与维护认知负担。

## 6. 正式判定规则
- 正式验收环境仅限非沙盒宿主机（可访问 `host.orb.internal` 且具备真实 `/dev/shm`）。
- `gating single` 通过条件：`RC=0` 且三核心 marker 完整。
- `gating stress` 通过条件：`FAIL=0` 且 `PASS>=1`。
- 全 `SKIP` 视为未收口，不可判定通过。

## 7. 当前工作区状态
- 已提交最新调度提交：`b7baec8 feat: accept phase E3 and dispatch E4 crc32 task`
- 当前存在未提交变更：会话易变文件（`.centaur*`、`CODE_MAP.md`、`LESSONS.md`）随运行更新；工作区同时存在 F3 相关源码与调度文档变更。
- 当前处于 Phase H 执行窗口：H0/H1/H2/H3/H4 与 `H5.a~H5.l` 已完成；`H6.b.1.b.5` 已通过并满足 `READY_FOR_H6B1B`，当前执行 `H6.b.1.b`（1 小时等价审计），其后进入 `H6.b.2` 10 小时复核。

## 8. 下一阶段工作
- Phase H 优先顺序（P0）：H0/H1/H2（已完成）-> H3.a.2.c（运行闭环已完成，`READY_FOR_H3B`）-> H3.a.2.d（已完成，审计封板通过）-> H3.b（已完成，`READY_FOR_H4`）-> H4（已完成：`timeout/lease=500ms`）-> H5.a~H5.i（已完成）-> H5.h（已完成，结论 `BLOCK_H6`）-> H5.j/H5.k/H5.l（已完成）-> H6.a（已完成）-> H6.b.1.a（已完成）-> H6.b.1.a.1（已完成，`BLOCKED_ENV`）-> H6.b.1.a.2（已完成，`PROCEED_H6B1B`）-> H6.b.1.b.0（已完成，`KEEP_BLOCKED`）-> H6.b.1.b.1（废弃）-> H6.b.1.b.2（已完成）-> H6.b.1.b.3（已完成）-> H6.b.1.b.4（已完成）-> H6.b.1.b.4.a（已完成）-> H6.b.1.b.5.a（阻塞待补证）-> H6.b.1.b.5.b（当前）-> H6.b.1.b.5（待执行）-> H6.b.1.b（1 小时等价审计）-> H6.b.2（10 小时复核）。
- H1 执行闭环：H1.1（已完成）-> H1.2 系列（历史分支归档）-> H2（已放行）-> H1.3.b（已完成并提交 `dc3ef20`）。
- Phase G 解锁顺序：当前策略为“先完成 `H5.j/H5.k/H5.l + H6.a/H6.b` 并形成稳定性结论再判定 G1 放行”；`H5.i` 作为并行证据增强项，不单独触发解锁；G2/G3 仍依赖 G1 与 H6 结论。
- Phase I（Proposal 5.3）后续顺序：缓存策略基线 -> 最小淘汰原型 -> 预取原型 -> Prometheus 指标 -> 回归脚本。
- Phase J（`v1.0.0` 毕业门禁）后续顺序：混沌并发回归 -> 长稳审计 -> Benchmark 报告 -> 发布决议。
- Phase K（工程债与代码卫生）后续顺序：`K1/S3Factory` 处理（弃用标注或删除二选一）-> 回归验证 -> 文档化影响面。
- 为背压阶段补充验证基线：新增“高水位触发阻塞、低水位解除阻塞、超时快失败”三类固定 marker。
- `s3_worker.cpp` 拆分策略：满足 G0 门槛后启动 Phase G，顺序为 `worker_s3_bootstrap.*` -> `worker_upload_pipeline.*` -> `worker_cache_policy.*`，最后收敛主文件为事件循环壳层。
- 在重要合并前固定执行：
  - `gating single`
  - `gating stress (>=5 rounds)`
  - `recovery_auto` 单次 + 并发烟测 + cleanup 开关验证
  - `test_crc32_guard.sh`（一致性护栏不回退）

## 9. 本轮 Supervisor 调度记录（2026-02-28）
- `TASK.md` 尾部为空，未检测到上一轮 Worker 执行报告；本轮无可验收结果。
- `PLAN.md` 为空，判定为“调度面状态丢失”，已执行计划树重建。
- 维持全局判定为 `GREEN`：代码基线不变，当前动作属于流程恢复而非回滚。

## 10. 新增决策（执行中）
- 优先级 P0：`run_cfitsio_test.sh` 的并发隔离与快速失败治理（B1）已完成验收。
- 交付策略：保持最小外科路径，当前进入 B2 非沙盒验收阶段，要求输出可审计命令证据。

## 11. 本轮 Supervisor 验收记录（2026-02-28 16:31 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-02-28 16:27:08 CST），结论为 `成功`。
- 静态复核 `run_cfitsio_test.sh`：
  - 存在 `RUN_ID` + `TACHYON_SHM_NAME` 唯一化逻辑；
  - 存在 `__RUN_ID`、`__SHM_NAME` marker 输出；
  - 已移除全局 `pkill -9 tachyon_worker`，改为 `WORKER_PID` 定向回收。
- 验收判定：B1 通过；下一任务切换到 B2（非沙盒实证）。

## 12. 本轮 Supervisor 验收记录（2026-02-28 16:42 CST）
- 从 `TASK.md` 尾部读取到两次 Worker 成功报告（16:38 与 16:40），B2 验收项均满足：
  - `__BASH_N_RC=0`
  - `__RUN_ID` / `__SHM_NAME` marker 存在
  - `[CFITSIO-Test] PASS`
  - `__CMD_RC=0`
- 判定：
  - `PLAN.md` 中 B2 标记为 `[x]`
  - 本次已完成状态回填，B3 标记为 `[x]`
  - Phase B 收口完成，下一派工切换至 C1（背压现状诊断）

## 13. 本轮 Supervisor 验收记录（2026-02-28 17:01 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-02-28 16:55:53 CST），结论为 `成功`。
- C1 验收项满足：
  - 静态证据 >= 5 条（实际 14 条，均含文件路径 + 行号）
  - 明确判定“当前不具备自适应背压能力”并给出代码依据
  - 缺口/风险 >= 3 条，且均绑定具体代码位置
- C2 输入材料满足：
  - 已给出最小可验证实验草案（触发条件、观测指标、通过/失败判定齐全）
- 判定：
  - `PLAN.md` 中 C1 标记为 `[x]`
  - `PLAN.md` 中 C2 标记为 `[x]`
  - 下一派工切换至 D1（同文件并发一致性静态诊断）

## 14. 本轮 Supervisor 验收记录（2026-02-28 17:15 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-02-28 17:12:50 CST），结论为 `成功`。
- D1 验收项满足：
  - 静态证据 >= 6 条（实际 10+ 条，均含文件路径 + 行号）
  - 明确判定“当前不具备 Per-File RW-Lock”，且给出多点代码依据
  - 候选锁点 >= 3 条（实际 4 条），均绑定风险与规避建议
  - 已产出 D2 输入草案（最小锁协议 + CRC32 挂载建议）
- 判定：
  - `PLAN.md` 中 D1 标记为 `[x]`
  - 下一派工切换至 D2（方案定稿与验收基线固化）

## 15. 本轮 Supervisor 验收记录（2026-02-28 17:28 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-02-28 17:25:04 CST），结论为 `成功`。
- D2 验收项满足：
  - 单一方案已覆盖锁模型/锁顺序/关键路径时序/超时失败策略/CRC32 挂点五要素。
  - 最小验证计划给出 6 条用例，均包含触发条件、观测指标、通过条件、失败判定，并标注复用或新增任务。
  - 实施切分给出 4 批次（P1~P4），每批次均绑定改动边界与风险控制点。
  - 本轮仅在 `TASK.md` 反馈区追加文档，未修改业务代码。
- Proposal 对齐复核：
  - 已复核 `PROPOSAL` 5.2（文件级并发锁 + CRC32 一致性目标），D2 方案与目标一致，方向未偏离。
- 判定：
  - `PLAN.md` 中 D2 标记为 `[x]`，Phase D 收口完成。
  - 新增 Phase E（E1~E4）作为工程化落地任务树，下一派工切换至 E1。

## 16. 本轮 Supervisor 验收记录（2026-02-28 18:13 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-02-28 18:12:11 CST），结论为 `成功`。
- E1 验收项满足：
  - 文件改动满足边界要求：`src/core/layout.hpp`、`src/core/allocator.cpp`、`src/core/per_file_rwlock.hpp`。
  - 锁基础设施落地完整：`PerFileRWLock`、`owner_session_id`、`lease_deadline_ns`、`lock_epoch`、`meta_offset` 寻址、`try_acquire_read/write`、`PerFileReadGuard/PerFileWriteGuard`。
  - 共享内存初始化已与 `max_files` 对齐，且默认 `per_file_locking_enabled=0` 保留回退路径。
  - 编译验证通过：`cmake -S . -B build` 与 `cmake --build build -j` 均 `RC=0`。
- 判定：
  - `PLAN.md` 中 E1 标记为 `[x]`。
  - Phase E 进入 E2（Shim 路径接入）派工阶段。

## 17. 本轮 Supervisor 验收记录（2026-02-28 22:36 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-02-28 18:29:04 +0800）及补充报告（2026-02-28 18:29:41 +0800），结论为 `成功`。
- E2 验收项满足（静态复核 `src/shim/shim.cpp`）：
  - `open_tachyon_handle`、`shim_fwrite`、`shim_fread`、`shim_fsync_handle`、`shim_fclose` 已接入 `PerFileReadGuard/PerFileWriteGuard`。
  - `resolve_meta_offset` 已落地，并统一用于 `WRITE_PAGE/READ_MISS/FSYNC/FILE_CLOSE` 事件路径的 `meta_offset` 传递。
  - 锁超时失败已统一映射为 `errno=ETIMEDOUT`。
  - 新增锁顺序保护：在等待 Per-File 锁前检查 `allocator_lock` 持有深度，违例以 `errno=EDEADLK` 快速失败。
  - Worker 回报编译验证通过：`cmake -S . -B build` 与 `cmake --build build -j` 均 `RC=0`。
- 判定：
  - `PLAN.md` 中 E2 标记为 `[x]`。
  - Phase E 进入 E3（Worker + Recover 路径接入）派工阶段。

## 18. 本轮 Supervisor 验收记录（2026-02-28 23:06 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-02-28 22:58:35 CST），结论为 `成功`。
- E3 验收项满足（静态复核 `src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`）：
  - `upload_file_to_s3` 关键状态段、`FSYNC/FILE_CLOSE` 事件关键段、`recover-orphans` 上传与收敛段均接入 `PerFileWriteGuard`。
  - 锁顺序约束已加入：等待 Per-File 锁前检查 `allocator_lock` 深度，违例快速失败并置 `errno=EDEADLK`。
  - 网络调用前检查已落地：`CreateMultipartUpload`/`UploadPart`/`PutObject`/`CompleteMultipartUpload` 路径均有“不得持有 `allocator_lock`”防线。
  - Worker/Recover 锁获取超时语义一致：`errno=ETIMEDOUT`；报告中提供首次构建报错与修复后构建通过证据。
- 判定：
  - `PLAN.md` 中 E3 标记为 `[x]`。
  - Phase E 进入 E4（CRC32 挂点与回归）派工阶段。

## 19. 本轮 Supervisor 验收记录（2026-03-01 00:13 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-03-01 00:06:01 +0800），结论为 `成功`。
- E4 验收项满足（静态复核 `src/shim/shim.cpp`、`src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`、`tests/scripts/test_crc32_guard.sh`）：
  - Shim 写路径在有效写入后刷新 CRC32 元数据，truncate 路径重置 CRC 元数据。
  - Worker 与 Recover 上传前均执行 CRC32 复核，失配语义统一为 `errno=EILSEQ` + 可诊断日志 + `false` 返回。
  - 兼容策略已落地：无历史 CRC 元数据时采用 seed 模式发布后继续执行，兼容旧数据。
  - 最小回归脚本 `test_crc32_guard.sh` 覆盖“通过 + 失配”双场景，关键 marker（`__CRC_OK`、`__CRC_MISMATCH_DETECTED`、`__CMD_RC`）齐全。
  - Worker 回报构建与脚本验证均 `RC=0`（其中失配子场景返回 `__CMD_RC=1` 且被脚本正确判定为预期失败）。
- Proposal 对齐复核：已复核 `PROPOSAL` 5.2，当前实现与目标一致，方向未偏离。
- 判定：
  - `PLAN.md` 中 E4 标记为 `[x]`，Phase E 收口完成。
  - 新增 Phase F（F1~F4）任务树，下一派工切换至 F1（水位观测与门控元数据）。

## 20. 本轮 Supervisor 决策记录（2026-03-01 00:51 CST）
- 触发背景：收到“`s3_worker.cpp` 过大是否应拆分、何时拆分”的评估请求。
- 静态评估要点：
  - 文件规模：`3099` 行，约 `115118` 字节。
  - 近阶段改动热度高（最近 30/90 天提交均集中于该文件），且当前仍处于 Phase F（背压语义演进窗口）。
  - 高耦合面集中在事件协议（Shim）、恢复流程（Recover）、共享内存布局与锁序（Core）。
- 决策：不在 F1/F2 期间立即大拆；采用“先稳语义、后拆结构”的两段策略。
  - 低风险可先拆：`worker_s3_bootstrap.*`（配置/桶校验/同步辅助）。
  - 主体拆分窗口：建议在 F3 验收后启动，按 `upload_pipeline` -> `cache_policy` 顺序推进。
- 启动门槛（与 PLAN G0 对齐）：`gating single`、`gating stress`、`recovery_auto`、`test_crc32_guard.sh`、背压脚本全绿，且 48 小时无 P0/P1 回归。

## 21. 本轮 Supervisor 验收记录（2026-03-01 01:03 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-03-01 00:59:59 CST），结论为 `成功`。
- F1 验收项满足（静态复核 `src/core/layout.hpp`、`src/core/backpressure.hpp`、`src/core/allocator.cpp`、`src/tools/tachyon_recover.cpp`）：
  - `SuperBlock` 已新增 `backpressure_high_watermark_pages`、`backpressure_low_watermark_pages`、`backpressure_gate_state` 三项背压元数据，且保持 ring buffer 相对布局语义不变。
  - 共享内存格式化默认值已落地：`high=total_pages`、`low=total_pages`、`gate_state=DISABLED`，满足默认 no-op 兼容策略。
  - 已提供统一读取接口 `read_backpressure_snapshot()` 与状态字符串映射 `backpressure_gate_state_to_cstr()`，可供 F2/F3 复用。
  - `tachyon_recover stats` 已接入固定 marker：`[Stats][Backpressure] high_pages=... low_pages=... gate_state=... gate_state_code=... no_op=...`。
  - Worker 回报构建与最小运行验证通过：`cmake -S . -B build`、`cmake --build build -j`、`bash -n tests/scripts/test_crc32_guard.sh` 均成功，运行态输出含背压 marker 且 `__CMD_RC=0`。
- 判定：
  - `PLAN.md` 中 F1 标记为 `[x]`。
  - Phase F 切换至 F2（Shim 写路径背压原型）派工阶段。

## 22. 本轮 Supervisor 验收记录（2026-03-01 02:53 CST）
- 从 `TASK.md` 尾部读取到 Worker 执行报告（2026-03-01 02:52:16 +0800），结论为 `成功`。
- F2 验收项满足（静态复核 `src/shim/shim.cpp`）：
  - `shim_fwrite` 写主循环已接入 `wait_for_backpressure_gate_open()`，实现高水位进入 `THROTTLED`、低水位恢复 `OPEN` 的门控切换。
  - 超时失败语义统一：等待截止后返回 `-1` 且 `errno=ETIMEDOUT`，并输出固定 marker `event=timeout`。
  - 锁序红线保持：背压等待仅通过短临界区读取 `used_pages`，不存在“持 `allocator_lock` 等待门控/Per-File 锁”的路径。
  - 默认兼容保持：当 `gate_state=DISABLED`（未配置背压水位）时，写路径直接放行，行为与基线一致（no-op）。
  - Shim marker 已覆盖 `event=enter_throttled`、`event=exit_throttled`、`event=timeout`、`event=config`；`tachyon_recover stats` 保持 `[Stats][Backpressure]` 观测输出。
- 环境与验证说明：
  - 任务原命令在 sandbox 下出现 `shm_open failed: Permission denied`，属运行环境限制，不构成代码阻塞。
  - Worker 在可访问 `/dev/shm` 的等价探测中补齐超时路径证据与 stats marker，满足本轮最小验收口径。
- 判定：
  - `PLAN.md` 中 F2 标记为 `[x]`。
  - Phase F 切换至 F3（Worker 消费侧唤醒链路）派工阶段。

## 23. 本轮 Supervisor 验收记录（2026-03-03 02:39 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-03 02:20:52 +0800）与 Validator 报告（2026-03-03 02:36:32 +0800），最终结论为 `驳回`。
- F3 验收判定：
  - 通过项：锁序红线检查通过；`gate_state=DISABLED` 的 no-op 兼容语义保持。
  - 不通过项：缺少 Worker `event=notify_open` 运行态日志；本轮未提供独立可复现实验闭环；最小验证链路证据不完整。
  - 边界问题：出现 `D AGENTS.md`、`D run_workflow.py`，超出 F3 任务范围。
- 调度动作：
  - `PLAN.md` 中 F3 由 `[ ]` 调整为 `[!]`（阻塞）。
  - 在 F3 下新增 F3.1/F3.2/F3.3 诊断分支，下一派工切换到 F3.1（先清理边界外改动）。

## 24. 本轮 Supervisor 验收记录（2026-03-03 02:56 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-03 02:48:32 CST）与 Validator 报告（2026-03-03 02:50:27 CST），并复跑 `git status --short`、`git diff --name-status`、`git diff --name-status --cached`，最终结论为 `驳回`。
- F3.1 验收判定：
  - 通过项：`AGENTS.md`、`run_workflow.py` 未再出现删除或修改，边界污染主因已从“删除变更”转移。
  - 不通过项：暂存区仍包含 5 个越界新增文件（`.centaur_project.json`、`.centaur_prompts_backup/20260303_013843/AGENTS.md`、`.centaur_state.json`、`CODE_MAP.md`、`LESSONS.md`），不满足“仅保留 F3 相关源码与调度文档”。
  - 过程缺口：仅提供 `git diff --name-status` 不足以覆盖暂存区新增项，需强制纳入 `--cached` 视图作为边界验收基线。
- 调度动作：
  - `PLAN.md` 中 F3.1 由 `[ ]` 调整为 `[!]`。
  - 在 F3.1 下新增 F3.1.a/F3.1.b，下一派工切换到 F3.1.a（先清暂存区越界新增文件，再做双视图复验）。

## 25. 本轮 Supervisor 决策记录（2026-03-03 03:00 CST）
- 触发背景：收到人工指令“不要再处理/清理会话易变文件（会持续更新）”。
- 决策：
  - 将 `.centaur*`、`CODE_MAP.md`、`LESSONS.md` 定义为“会话易变文件”，后续仅观测，不执行清理、回滚、删除。
  - F3 阻塞根因回归为单一技术问题：缺少 `event=notify_open` 运行态证据；不再把易变文件作为阻塞项。
  - `PLAN.md` 中 F3.1 标记为 `[~]`（废弃），下一派工直接切换至 F3.2（最小复现场景与证据补齐）。
- 约束：
  - 后续 TASK 不得要求 Worker 对上述易变文件执行 `git restore`、`git rm`、`git reset` 等清理动作。

## 26. 本轮 Supervisor 决策记录（2026-03-03 03:04 CST）
- 触发背景：收到人工指令“增加代码分析任务，先通过静态分析查找 bug”。
- 决策：
  - 在 `PLAN.md` 中将 F3 路径调整为“静态分析优先”：新增/改写 F3.2 为静态分析任务，原运行复现实验顺延到 F3.3，复验顺延到 F3.4。
  - 本轮派工切换为只读分析任务：先做 Worker/Shim 背压唤醒链路静态走查，产出候选根因与最小修复建议，再决定运行态实验参数。
- 约束：
  - 静态分析阶段禁止修改业务代码；仅允许读取源码、整理证据、输出诊断结论。

## 27. 本轮 Supervisor 验收记录（2026-03-03 03:23 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-03 03:10:30 CST）与 Validator 报告（2026-03-03 03:16:06 CST），最终结论为 `通过`。
- F3.2 验收判定：
  - 通过项：静态证据 12 条（均含文件 + 行号 + 行为判断），候选根因 3 条且已排序，最小修复建议覆盖“改动点 + marker + 回归建议”三要素。
  - 关键结论：`notify_open` 缺失并非单点缺陷，主因是“门控状态迁移跨 Shim/Worker 双路径发生 + 观测 marker 不统一”；其次是 Worker 触发条件仅绑定“reclaimed>0”场景导致覆盖不足。
  - 边界合规：Worker 明确声明本轮未修改业务代码；Validator 抽样复核关键行号与结论一致。
- 调度动作：
  - `PLAN.md` 中 F3.2 由 `[ ]` 调整为 `[x]`。
  - 下一派工切换至 F3.3：按 F3.2 建议执行最小复现场景，补齐 `event=notify_open`/`event=wakeup|timeout` 运行态原样日志证据链。

## 28. 本轮 Supervisor 验收记录（2026-03-03 04:01 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-03 03:42:30 CST）与 Validator 报告（2026-03-03 03:59:11 +0800），最终结论为 `驳回`。
- F3.3 验收判定：
  - 通过项：三轮均使用 `high > low > 0`；已提交 `__WRITE_RC`、`__STATS_RC` 与 `[Stats][Backpressure]` 片段；已给出失败证据表与卡点结论；已声明“未修改业务代码”。
  - 不通过项：未提供 Worker `event=notify_open` 原样日志，且同轮缺失 Shim `event=wakeup|timeout`；Round2/3 出现命令级错误（`Bad file descriptor`、`SyntaxError`），导致复现链路不稳定。
  - 交叉证据：Validator 独立复跑可触发 `event=enter_throttled` 与 `event=timeout`，说明环境可进入节流态；但 `notify_open` 仍缺失，F3 主阻塞未解除。
- 调度动作：
  - `PLAN.md` 中 F3.3 由 `[ ]` 调整为 `[!]`，并新增 F3.3.a/F3.3.b 诊断分支，避免盲目重试。
  - 下一派工切换至 F3.3.a：先修正 hold/触发命令并固化稳定 `THROTTLED` 证据，再推进 `notify_open` 取证。

## 29. 本轮 Supervisor 验收记录（2026-03-03 16:28 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-03 15:50:43 CST）与 Validator 报告（2026-03-03 16:19:55 CST），最终结论为 `通过`。
- F3.3.a 验收判定：
  - 通过项：已提供 `source tachyon.env` 与 `high > low > 0` 参数证据；3 轮均检出 `event=enter_throttled + event=timeout`；每轮均含 `__WRITE_RC`、`__STATS_RC` 与 `[Stats][Backpressure]`；命令级错误（`Bad file descriptor`/`SyntaxError`）为 0；已声明未修改业务代码。
  - 交叉核验：Validator 抽样 grep 与提权复跑均复现关键 marker；判定 F3.3.a“命令稳定性收敛”目标达成。
  - 保留问题：`event=notify_open` 仍未在同轮证据链中出现，F3 主阻塞未解除。
- 调度动作：
  - `PLAN.md` 中 F3.3.a 由 `[ ]` 调整为 `[x]`，F3.3 保持 `[!]`。
  - 下一派工切换至 F3.3.b：在已稳定命令模板上补齐 Worker `event=notify_open` 同轮原样证据，并附 `__WRITE_RC`、`__STATS_RC` 与 `[Stats][Backpressure]`。

## 30. 本轮 Supervisor 验收记录（2026-03-05 12:18 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 12:14:35 CST）与 Validator 报告（2026-03-05 12:17:07 CST），最终结论为 `通过`。
- F3.3.b 验收判定：
  - 通过项：已提供 `source tachyon.env`、共享内存可达性检查与 `high > low > 0` 参数证据；按梯度策略执行并说明未切换到 B(3/2) 的原因。
  - 闭环证据：同轮出现 `event=notify_open + event=enter_throttled + event=timeout`，满足 F3.3.b 核心验收要求。
  - 阈值穿越：已提供 `used_pages=4 >= high_pages=4` 与 `used_pages=1 < low_pages=3` 原样日志证据。
  - 稳定性：`__WRITE_RC=0`、`__STATS_RC=0`、`[Stats][Backpressure]` marker 齐全，且未出现 `Bad file descriptor`、`SyntaxError`、`No such file`。
  - 边界合规：Worker 明确声明未修改业务代码；本轮仅追加 `TASK.md` 留档。
- 调度动作：
  - `PLAN.md` 中 F3.3.b 由 `[ ]` 调整为 `[x]`，F3.3 由 `[!]` 调整为 `[x]`，F3 主任务由 `[!]` 调整为 `[ ]`（解除阻塞，待 F3.4 复验收口）。
  - 下一派工切换至 F3.4：在当前工作区复跑 F3 验收命令并提交完整 marker/RC 证据链，为进入 F4 提供稳定门槛。

## 31. 本轮 Supervisor 验收记录（2026-03-05 12:45 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 12:26:36 CST）与 Validator 报告（2026-03-05 12:43:38 CST），最终结论为 `通过`。
- F3.4 验收判定：
  - 通过项：已提供 `source tachyon.env` 与 `high > low > 0` 参数证据；两轮留档均包含 `hold.log`、`write.log`、`worker.log`、`stats.log` 原样路径。
  - 闭环证据：Round2 同轮出现 `event=notify_open + event=enter_throttled + event=timeout`，满足 F3.4 核心条件。
  - 阈值穿越：已提供 `used_pages=3 >= high_pages=3` 与 `used_pages=0 < low_pages=2` 原样日志证据。
  - 稳定性：`__WRITE_RC=0`、`__STATS_RC=0`、`[Stats][Backpressure]` marker 齐全；日志未出现 `Bad file descriptor`、`SyntaxError`、`No such file`。
  - 边界合规：Worker 声明未修改业务代码；本轮仅追加 `TASK.md`。
  - 环境注意：未提权复跑会出现 `shm_open failed: Permission denied`；提权后复验通过。
- 调度动作：
  - `PLAN.md` 中 F3.4 由 `[ ]` 调整为 `[x]`，F3 由 `[ ]` 调整为 `[x]`，M3 阶段正式收口。
  - 下一派工切换至 F4：新增背压最小回归脚本并验证“触发/解除/超时”三类场景固定 marker。

## 32. 本轮 Supervisor 验收记录（2026-03-05 12:58 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 12:55:37 CST）与 Validator 报告（2026-03-05 12:57:41 CST），最终结论为 `通过`。
- F4 验收判定：
  - 通过项：`tests/scripts/test_backpressure_guard.sh` 已新增并可执行，`bash -n` 与实跑均通过。
  - 三类场景证据齐全：日志同轮命中 `event=enter_throttled`、`event=notify_open`、`event=timeout`。
  - 固定 marker 满足：`__BP_TRIGGER_OK=1`、`__BP_RELEASE_OK=1`、`__BP_TIMEOUT_OK=1`、`__BP_CMD_RC=0`。
  - 命令级错误检查通过：未检出 `Bad file descriptor`、`SyntaxError`、`No such file`。
  - 边界合规：Worker 声明未修改业务代码；本轮交付为测试脚本与 `TASK.md` 回填。
- 调度动作：
  - `PLAN.md` 中 F4 由 `[ ]` 调整为 `[x]`，Phase F 正式收口。
  - 下一派工切换至 G0：执行 Phase G 启动门槛核验任务（全链路脚本全绿 + 48 小时 P0/P1 回归审计）。

## 33. 本轮 Supervisor 验收记录（2026-03-05 13:27 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 13:18:16 CST）与 Validator 报告（2026-03-05 13:26:15 CST），最终结论为 `驳回`。
- G0 验收判定：
  - 不通过项：G0 脚本矩阵未全绿，`read_miss_rollback`、`read_miss_stress`、`recovery_auto`、`recovery_auto_cleanup` 均 `RC=1`，`__MATRIX_RC_SUM=4`。
  - 关键阻塞 1：`read_miss_rollback` 稳定失败于 `first_read_expected_fail`，证据为 `__MISS_INJECT_METHOD=delete` 且 `__RC1=0`，`__FIRST_READ_FAILED/__GREP_OK/__CMP_OK` 均缺失。
  - 关键阻塞 2：`recovery_auto` 双分支稳定失败于 orphan precheck，证据为 `[RECOVER_ORPHAN_PRECHECK][CRC32] MISMATCH` 且 `expected_size=56623104`、`actual_size=57671680`。
  - 通过项：`crc32_guard` 与 `backpressure_guard` 均通过；命令级错误关键词（`Bad file descriptor`、`SyntaxError`、`No such file`）未检出。
  - 审计结论：本轮无法给出“48 小时无 P0/P1 回归”通过结论，按门槛规则判定存在至少 P1 级回归风险。
- 调度动作：
  - `PLAN.md` 中 G0 由 `[ ]` 调整为 `[!]`（阻塞）。
  - 在 G0 下新增 G0.1~G0.4 诊断/修复分支，执行顺序为“静态诊断 -> 最小补丁 -> 局部回归 -> 全矩阵复验”。
  - 下一派工切换至 G0.1（先定位 `first_read_expected_fail` 根因并产出最小补丁建议）。

## 34. 本轮 Supervisor 验收记录（2026-03-05 13:51 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 13:42:34 CST）与 Validator 报告（2026-03-05 13:48:09 CST），最终结论为 `通过`。
- G0.1 验收判定：
  - 通过项：静态证据满足数量与结构要求（12 条，均含“文件路径 + 行号 + 行为解释”）。
  - 根因收敛：已给出唯一主根因“`fclose` 不等待 `FILE_CLOSE` 回收完成，delete 后首读仍可命中 READY 本地页”，可解释 `__RC1=0` 与 `__FIRST_READ_FAILED/__GREP_OK` 缺失。
  - 方案边界清晰：补丁建议限定在 `tests/scripts/test_read_miss_rollback.sh` 增加回收屏障，不改 `src/shim/shim.cpp` 与 `src/worker/s3_worker.cpp` 协议语义。
  - 验证集完整：已给出 `gating single` 与最小 stress 验收口径，覆盖 `__FIRST_READ_FAILED`、`__GREP_OK`、`__CMP_OK` 三个核心 marker。
  - 边界合规：Worker 声明未修改业务代码；Validator 时间戳与抽样检索结论一致。
- 调度动作：
  - `PLAN.md` 中 G0.1 由 `[ ]` 调整为 `[x]`。
  - 保持 G0 为 `[!]`（仍有 `recovery_auto` 尺寸失配阻塞未解）。
  - 下一派工切换至 G0.2：静态诊断 `recovery_auto` orphan precheck `expected_size=56623104` vs `actual_size=57671680` 的唯一根因与最小补丁建议。

## 35. 本轮 Supervisor 验收记录（2026-03-05 14:08 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 13:59:23 +0800）与 Validator 报告（2026-03-05 14:05:28 +0800），最终结论为 `通过`。
- G0.2 验收判定：
  - 通过项：静态证据满足数量与结构要求（14 条，均含“文件路径 + 行号 + 行为解释”）。
  - 根因收敛：已给出唯一主根因“`per_file_locking_enabled=0` 导致 precheck 与写入并发无互斥，`expected_size` 与 `actual_size` 跨写入 epoch”。
  - 数值解释闭环：`57671680-56623104=1048576`，与 `dd bs=1M` 单次写粒度一致，可解释稳定 1MiB 偏差。
  - 方案边界清晰：补丁建议限定在“Worker 启用 Per-File 锁 + CRC32 size 一致性 marker”，未扩散至 S3 协议层与 layout 结构。
  - 验证集完整：已覆盖 `recovery_auto` 普通分支与 `RECOVERY_AUTO_CLEANUP_S3=1` 分支，并定义 `expected_size == actual_size` 验收口径。
  - 边界合规：Worker 声明未修改业务代码；Validator 抽样复核与独立复现一致。
- 调度动作：
  - `PLAN.md` 中 G0.2 由 `[ ]` 调整为 `[x]`。
  - 保持 G0 为 `[!]`（G0.3 补丁落地与局部回归尚未完成）。
  - 下一派工切换至 G0.3：按 G0.1/G0.2 结论实施最小外科补丁并执行局部回归（`gating single` + `recovery_auto` 普通/cleanup）。

## 36. 本轮 Supervisor 验收记录（2026-03-05 14:44 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 14:24:31 +0800）与 Validator 报告（2026-03-05 14:41:08 +0800），综合结论为 `通过（附带归因复核风险）`。
- G0.3 验收判定：
  - 通过项：`test_read_miss_rollback.sh` 已输出 `__CACHE_RECLAIM_BARRIER_OK=1`，且 `__FIRST_READ_FAILED=1`、`__GREP_OK=1`、`__CMP_OK=1` 全满足。
  - 通过项：`bash tests/scripts/test_recovery_auto.sh` 与 `RECOVERY_AUTO_CLEANUP_S3=1 bash tests/scripts/test_recovery_auto.sh` 均 `RC=0`，且出现 `[Recovery-Auto] PASS`。
  - 通过项：两分支均未出现 `RECOVER_ORPHAN_PRECHECK][CRC32] MISMATCH`，并出现 `expected_size == actual_size` 且 `size_match=1` 的统一 marker。
  - 保留风险：当前工作区存在历史未提交改动，且 `src/worker/s3_worker.cpp` 同时包含 backpressure 片段，需在 G0.4 补齐“改动范围一致性与归因切分”证据后再做最终放行。
- 调度动作：
  - `PLAN.md` 中 G0.3 由 `[ ]` 调整为 `[x]`（功能口径通过）。
  - 保持 G0 为 `[!]`（门槛未解除；待 G0.4 全矩阵与 48 小时审计）。
  - 下一派工切换至 G0.4：先做归因复核，再执行全矩阵复验并汇总审计结论。

## 37. 本轮 Supervisor 验收记录（2026-03-05 15:31 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 14:57:47 +0800）与 Validator 报告（2026-03-05 15:07:04 +0800，含 15:14:51 补充说明），最终结论为 `通过`。
- G0.4 验收判定：
  - 改动范围一致性复核通过：`tests/scripts/test_read_miss_rollback.sh`、`src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp` 的 diff 证据与归因说明一致。
  - 全矩阵复验通过：`read_miss_rollback`、`read_miss_stress`、`recovery_auto`、`recovery_auto_cleanup`、`crc32_guard`、`backpressure_guard` 均 `RC=0` 且关键 marker 齐全。
  - 失败信号审计通过：未出现 `size_match=0`、`Bad file descriptor`、`SyntaxError`、`No such file`；`CRC32 MISMATCH` 仅在 `crc32_guard` 负路径出现，判定为预期。
  - 稳定性观察项：`recovery_auto` 曾出现一次 `Failed to acquire per-file lock for commit: Connection timed out`，重试后通过，定性为并发窗口下的可预期抖动。
- 调度动作：
  - `PLAN.md` 中 G0.4 由 `[ ]` 调整为 `[x]`，并将 G0 由 `[!]` 调整为 `[x]`（阻塞解除）。
  - 阶段状态切换：Phase G 从“门槛核验”进入“执行拆分”，下一派工切换至 G1（低风险拆分 `worker_s3_bootstrap.*`）。

## 38. 本轮 Supervisor 决策记录（2026-03-05 15:32 CST）
- 触发背景：人工要求提升到低延迟领域标准，重点降低长尾延迟而非仅保证 `RC=0`。
- 决策：
  - 新增 Phase H（Per-File Lock 长尾延迟收敛，P0），任务序列为 `H0 -> H1 -> H2 -> H3 -> H4 -> H5 -> H6`。
  - Phase G 进入门禁推进模式：`G1` 依赖 `H0/H1` 完成后解锁，`G2/G3` 依赖 `H2~H5` 通过后解锁。
  - 验收口径升级：从“功能通过”升级为“功能通过 + 分位延迟阈值 + timeout 频率阈值”联合门禁。
- 调度动作：
  - 覆写 `TASK.md` 切换至 `H0`（先定义 SLO 与统一观测口径），避免在缺少可观测基线时继续功能拆分。

## 39. 本轮 Supervisor 验收记录（2026-03-05 16:04 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 15:52:33 +0800）与 Validator 报告（2026-03-05 15:56:52 +0800），最终结论为 `通过`。
- H0 验收判定：
  - 通过项：已给出按关键路径分组的 SLO 草案，覆盖 `lock_wait_ms(p50/p95/p99/p99.9)`、`timeout_rate`、`retry_success_rate`，并包含阈值、统计窗口与失败判定。
  - 通过项：已定义统一观测字段集合与 `obs_v1` 追加式 marker 方案，明确“保留旧前缀 + 追加键值对”的兼容策略，不破坏现有 grep/sed 脚本。
  - 通过项：已输出 H1 最小改动边界（`src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`）及明确非目标边界（不改锁算法/协议语义/测试断言）。
  - 证据充分：报告含可复核静态证据（文件路径 + 行号）；Validator 已独立抽样复核一致。
  - 边界合规：本轮仅 `TASK.md` 追加报告，未修改业务代码与测试脚本。
- 调度动作：
  - `PLAN.md` 中 H0 由 `[ ]` 调整为 `[x]`，并保持 G1 为门禁阻塞（待 H1 完成后再解锁）。
  - 将 H0 的 SLO/schema/实施边界提炼沉淀到 `DESIGN.md`，作为后续 H1~H5 统一实现约束。
  - 下一派工切换至 H1（最小观测埋点实现 + 低开销开关 + 样例日志 + 回归验证）。

## 40. 本轮 Supervisor 验收记录（2026-03-05 16:33 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 16:19:25 CST）与 Validator 报告（2026-03-05 16:31:38 CST），最终结论为 `驳回`。
- H1 验收判定：
  - 通过项：`obs_v1` 追加式格式与字段覆盖满足要求，且已见 Worker/Recover 样例与旧前缀 grep 证据。
  - 不通过项 1：同文件中混入 H1 边界外行为变更（`maybe_notify_backpressure_gate_open`、`per_file_lock_table.set_enabled(true)`），不满足“纯观测补丁”边界。
  - 不通过项 2：最小回归 `source tachyon.env && bash tests/scripts/test_recovery_auto.sh` 出现同命令 `RC=1` 与 `RC=0` 抖动，存在稳定性风险。
  - 不通过项 3：工作区存在任务边界外变更，无法形成“仅目标源码文件 + TASK.md 追加”的干净交付视图。
- 全局风险与技术债登记：
  - 长尾稳定性风险：`recover-orphans commit` 仍可触发 `per-file lock timeout`，需在 H1 修复后继续通过 H2/H3/H4 收敛。
  - 交付边界风险：当前工作区历史改动较多，后续验收必须强制附带显式边界证据（目标文件级 diff 与 grep 证据）。
- 调度动作：
  - `PLAN.md` 中 H1 由 `[ ]` 调整为 `[!]`。
  - 在 H1 下新增 H1.1/H1.2/H1.3 三个子任务，执行顺序为“纯观测收敛 -> 5 轮稳定复验 -> 边界兼容复核”。
  - 下一派工切换至 H1.1（先把本轮交付收敛为纯观测补丁，再进入稳定性复验）。
- 架构知识沉淀：
  - 本轮无新增架构/协议级设计结论，`DESIGN.md` 不做追加。

## 41. 本轮 Supervisor 验收记录（2026-03-05 16:58 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 16:49:58 +0800）与 Validator 报告（2026-03-05 16:57:01 +0800），最终结论为 `驳回`。
- H1.2 验收判定：
  - 不通过项：连续 5 轮稳定性条件被第 2 轮直接打破（Round2: `RC=1`、`__CMD_RC=1`、未命中 `[Recovery-Auto] PASS`）。
  - 通过项：失败证据留档完整（`/tmp/h1_2_recovery_auto_round2.out`、`/tmp/h1_2_recovery_auto_round2_grep.out`），已明确出现 `Failed to acquire per-file lock for commit`，且未见 `MISMATCH/CRC32 size mismatch`。
  - 通过项：边界合规，本轮未见业务源码越界改动（交付集中在 `TASK.md` 追加与日志证据）。
- 全局风险与技术债登记：
  - `recover-orphans commit` 锁超时仍为主阻塞，当前证据仅能定位到“并发窗口/锁状态残留”层级，尚未收敛到唯一根因。
  - 在未完成失败现场复盘前，继续直接跑 5 轮复验只会放大噪声，不具备验收价值。
- 调度动作：
  - `PLAN.md` 中 H1.2 由 `[ ]` 调整为 `[!]`，并新增 H1.2.a/H1.2.b 诊断分支。
  - 下一派工切换至 H1.2.a：先固定失败现场证据口径并确认故障是否稳定落在 `recover-orphans commit` 路径，再进入根因假设阶段。
- 架构知识沉淀：
  - 本轮 Worker 反馈未新增架构/协议级设计结论，`DESIGN.md` 无需追加。

## 42. 本轮 Supervisor 调度记录（2026-03-05 17:13 CST）
- 触发背景：人工指令要求“将 `PLAN.md` 优化同步进 `PROJECT_STATUS.md`，并覆写 `TASK.md` 下发 `H1.2.a`”。
- 同步结果：
  - 已将计划树优化同步到状态面：记录 `H1.2.c` 闭环节点、`Phase I`（Proposal 5.3）与 `Phase J`（`v1.0.0` 毕业门禁）新增路径。
  - 已更新“下一阶段工作”顺序，明确 `H1.2.a -> H1.2.b -> H1.2.c -> H1.3` 的执行链路。
- 派工结果：
  - 已整文件覆写 `TASK.md`，当前任务保持为 `H1.2.a`（失败现场复盘取证），并维持“仅追加反馈、禁止改业务代码与测试脚本”的边界约束。
- 架构知识沉淀：
  - 本轮为调度与计划同步，无新增架构/协议级设计结论，`DESIGN.md` 不追加。

## 43. 本轮 Supervisor 验收记录（2026-03-05 17:22 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 17:17:30 +0800）与 Validator 报告（2026-03-05 17:21:36 +0800），最终结论为 `通过`。
- H1.2.a 验收判定：
  - 通过项：已提供 1~6 轮完整证据（日志路径、`RC`、`__CMD_RC`、`[Recovery-Auto] PASS` 命中情况）。
  - 通过项：失败轮次明确为 Round6，关键上下文齐全：`Failed to acquire per-file lock for commit`、`meta_offset=284032`、`recover-orphans summary: recovered=0, failed=1`。
  - 通过项：已输出且仅输出 1 条根因假设，并归类为“测试并发窗口”。
  - 通过项：边界合规，本轮仅 `TASK.md` 追加，未修改业务代码与测试脚本。
- 全局风险与技术债登记：
  - 当前根因仍停留在“并发窗口”层级，尚未完成代码路径级唯一闭环；在 H1.2.b 完成前禁止直接进入修复或重跑 5 轮复验。
- 调度动作：
  - `PLAN.md` 中 H1.2.a 由 `[ ]` 调整为 `[x]`，P0 关键路径推进至 H1.2.b。
  - 下一派工切换至 H1.2.b：基于 H1.2.a 证据做唯一根因假设与最小修复建议（仅诊断，不改业务代码）。
- 架构知识沉淀：
  - 本轮 Worker 反馈未新增架构/协议级设计结论，`DESIGN.md` 无需追加。

## 44. 本轮 Supervisor 验收记录（2026-03-05 17:43 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 17:29:25 CST）与 Validator 报告（2026-03-05 17:34:47 CST），最终结论为 `通过`。
- H1.2.b 验收判定：
  - 通过项：已基于既有留档日志给出稳定事实基线，失败稳定落点为 Round6 的 `recover-orphans commit`，关键信号包含 `meta_offset=284032` 与 `recovered=0, failed=1`。
  - 通过项：已提供 >=8 条静态证据（实际 14 条），覆盖测试脚本并发时序、recover precheck/release/commit 锁路径、shim 写锁路径与锁参数一致性。
  - 通过项：仅输出 1 条唯一根因并完成排他性说明；归类为“测试并发窗口”，排除“参数口径问题/实现路径问题”。
  - 通过项：已给出 1 套最小外科修复建议（`tests/scripts/test_recovery_auto.sh` 在 Step6 前显式回收 `DD_PID`）及 5 轮复验计划草案；本轮未改业务代码或测试脚本。
- 全局风险与技术债登记：
  - 根因闭环已进入“高可信假设”阶段，但在 H1.2.c 补丁实证完成前仍保留验证风险。
  - 当前核心风险收敛为单点时序：`dd` 与 `recover-orphans commit` 的锁竞争窗口。
- 调度动作：
  - `PLAN.md` 中 H1.2.b 由 `[ ]` 调整为 `[x]`，P0 关键路径推进至 H1.2.c。
  - 下一派工切换至 H1.2.c：实施 `test_recovery_auto.sh` 单点最小修复并执行连续 5 轮复验，按 `__CMD_RC/PASS/锁超时信号` 判定。
- 架构知识沉淀：
  - 本轮结论属于故障归因与测试时序修复建议，未新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 45. 本轮 Supervisor 验收记录（2026-03-05 18:04 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 17:53:22 CST）与 Validator 报告（2026-03-05 18:01:51 CST），最终结论为 `驳回`。
- H1.2.c 验收判定：
  - 通过项：补丁边界合规（仅 `tests/scripts/test_recovery_auto.sh` 新增 `DD_PID` 的 `TERM + wait + 清空` 三行），`bash -n` 为 0。
  - 不通过项：连续 5 轮门禁未通过（Worker 结果 `1,0,1,1,1`；Validator 独立复现实测 `0,1,1,0,1`），均未达到“5/5 全绿”。
  - 关键信号：锁超时关键词（`Failed to acquire per-file lock` / `Connection timed out`）未命中，但失败轮稳定出现 `recover-orphans summary: recovered=0, failed=1`，并伴随 `[RECOVER_ORPHAN_PRECHECK][CRC32] MISMATCH`。
  - 结论：H1.2.b 的根因假设仅覆盖“锁竞争症状”，未覆盖当前一致性失败主因，禁止直接重跑补绿。
- 全局风险与技术债登记：
  - 风险主轴已从“提交锁超时”转为“precheck/commit 一致性时序不稳定”；若不先做单因子诊断，继续试错补丁会放大噪声并破坏归因可信度。
  - 当前工作区仍含 `tests/scripts/test_recovery_auto.sh` 未提交变更，后续验收需强制提供“改单因子 -> 逐轮证据 -> 首失败轮解释”链路。
- 调度动作：
  - `PLAN.md` 中 H1.2.c 由 `[ ]` 调整为 `[!]`，并新增 H1.2.d/H1.2.e 分支。
  - 下一派工切换至 H1.2.d：先完成单因子静态诊断与唯一根因假设，再进入替代最小补丁回合。
- 架构知识沉淀：
  - 本轮新增信息以运行态失败证据与调度决策为主，未新增架构/协议级规范，`DESIGN.md` 不追加。

## 46. 本轮 Supervisor 验收记录（2026-03-05 18:24 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 18:13:35 CST）与 Validator 报告（2026-03-05 18:27:58 CST），最终结论为 `通过`。
- H1.2.d 验收判定：
  - 通过项：已按 10 份历史日志给出逐轮证据表，覆盖 `RC/__CMD_RC/PASS/recovered,failed/锁超时信号`，且失败签名一致收敛到 `recovered=0, failed=1`。
  - 通过项：已给出且仅给出 1 条主根因，明确为“`shim_fwrite` 写入中断窗口下 CRC 元数据可能保留旧 `VALID` 快照”，并排除了“锁超时主因”“纯环境抖动主因”“worker 并发上传主因”。
  - 通过项：已输出 1 套替代最小补丁方案（`src/shim/shim.cpp` 的“先失效 CRC、后发布 CRC”语义）与 H1.2.e 连续 5 轮复验模板。
  - 边界合规：本轮仅在 `TASK.md` 反馈区追加，无业务代码与测试脚本修改。
- 全局风险与技术债登记：
  - 失败轮日志未直接出现 `CRC32 MISMATCH` 明文，当前根因主要由静态链路与失败签名支撑；H1.2.e 必须保留 `2>&1` 全量留档用于最终闭环。
  - H1.2 仍为阻塞态，需在 H1.2.e 达成“5/5 全绿”后再恢复主线门禁。
- 调度动作：
  - `PLAN.md` 中 H1.2.d 由 `[ ]` 调整为 `[x]`，P0 关键路径推进至 H1.2.e。
  - 覆写 `TASK.md` 下发 H1.2.e：在 `src/shim/shim.cpp` 实施替代最小补丁并执行连续 5 轮复验，按 `RC/__CMD_RC/PASS/recovered,failed/错误信号` 统一判定。
- 架构知识沉淀：
  - 已将“写路径崩溃安全 CRC 发布语义（先失效、后发布）”提炼追加到 `DESIGN.md`，作为后续 recover/precheck 语义基线。

## 47. 本轮 Supervisor 验收记录（2026-03-05 18:40 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 18:35:20 +0800）与 Validator 报告（2026-03-05 18:38:41 +0800），最终结论为 `驳回`。
- H1.2.e 验收判定：
  - 通过项：连续 5 轮功能口径全部满足（`__ROUND_RC=0`、`__CMD_RC=0`、`[Recovery-Auto] PASS`、`recover-orphans summary: recovered=1, failed=0`），且未检出 `CRC32 MISMATCH`/`Failed to acquire per-file lock`/`Connection timed out`。
  - 不通过项：交付边界违约，当前快照仍存在 `tests/scripts/test_recovery_auto.sh` 改动，未满足任务契约“仅 `src/shim/shim.cpp` + `TASK.md`”。
  - 结论：本轮失败属于流程边界问题而非功能问题；禁止直接按“功能通过”放行。
- 全局风险与技术债登记：
  - 边界治理风险：若不先清理/隔离残留脚本改动，后续 H1 验收将持续出现“功能通过但流程驳回”的重复失败。
  - 验收可信度风险：在脏工作区下运行复验，会削弱“改单因子 -> 证据闭环”的可审计性。
- 调度动作：
  - `PLAN.md` 中 H1.2.e 由 `[ ]` 调整为 `[!]`，并新增 H1.2.e.1（边界收敛 + 5 轮复验）作为唯一前置分支。
  - 覆写 `TASK.md` 下发 H1.2.e.1：先完成 `tests/scripts/test_recovery_auto.sh` 残留改动隔离，再在“仅 `src/shim/shim.cpp` + `TASK.md`”范围内复跑 5 轮并提交双证据。
- 架构知识沉淀：
  - 本轮新增信息为流程边界治理结论，不涉及新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 48. 本轮 Supervisor 验收记录（2026-03-05 19:02 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 18:50:46 CST）与 Validator 报告（2026-03-05 18:59:30 CST），最终结论为 `驳回`。
- H1.2.e.1 验收判定：
  - 通过项：边界收敛达标，`tests/scripts/test_recovery_auto.sh` 与 `HEAD` 零差异（`__SCRIPT_DIFF_EMPTY=1`），且目标约束文件只剩 `src/shim/shim.cpp`。
  - 通过项：`src/shim/shim.cpp` 语义保持 H1.2.e 最小补丁（写前失效 CRC 元数据、写后发布 CRC 元数据），`bash -n` 与 `cmake --build build --target tachyon_shim -j` 均通过。
  - 不通过项：Worker 最终组 5 轮结果为 `4/5`，Round3 出现 `Failed to acquire per-file lock for commit: Connection timed out`，同轮 `recover-orphans summary: recovered=0, failed=1`。
  - 结论：本轮失败已从“交付边界问题”转为“间歇性稳定性问题”，不得按功能通过直接放行。
- 全局风险与技术债登记：
  - 运行面敏感风险：Validator 提权同快照可复验 5/5 全绿，而 Worker 同执行面存在 `4/5` 结果，说明当前仍缺少跨轮次统计稳定性证据。
  - 收敛策略风险：若继续沿用单次 5 轮门禁，容易被偶发时序放大；需扩展样本窗口并固定证据结构后再做放行判断。
- 调度动作：
  - `PLAN.md` 中 H1.2.e.1 由 `[ ]` 调整为 `[!]`，并新增 H1.2.e.2（同执行面 20 轮稳定性复验）作为唯一前置分支。
  - 覆写 `TASK.md` 下发 H1.2.e.2：在一致执行面完成 20 轮复验与分桶统计；若存在失败，必须提交首失败轮上下文与唯一归因，作为后续 H2/H3 决策输入。
- 架构知识沉淀：
  - 本轮新增信息以稳定性证据和调度门禁为主，未新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 49. 本轮 Supervisor 调度记录（2026-03-05 19:18 CST）
- 触发背景：人工复核指出“`tests/scripts/test_recovery_auto.sh` 的改动可能属于未提交有效补丁，而非纯残留”；需纠正“边界越界”与“技术有效性”的口径混淆。
- 调整结论：
  - 保留流程结论：在 `H1.2.e` 验收上下文中，该脚本改动确属边界外改动，故流程驳回成立。
  - 修正技术结论：边界外不等于无价值；该改动可能对并发窗口有缓解作用，但尚未形成根因级闭环证据。
- 调度动作：
  - 已将 `PLAN.md` 的 `H1.2.e.2` 重构为 `H1.2.e.2.a~c` 三步：A/B/C 对照复验 -> 锁路径仅日志埋点 -> 唯一根因判定与修复入口决策。
  - 已覆写 `TASK.md` 下发 `H1.2.e.2.a`，要求先完成同执行面因果分离证据，禁止直接进入业务修复。
- 架构知识沉淀：
  - 本轮新增信息为调度口径与诊断路径重构，不涉及新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 50. 本轮 Supervisor 验收记录（2026-03-05 19:54 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 19:42:27 CST）与 Validator 报告（2026-03-05 19:50:14 CST），最终结论为 `通过`。
- H1.2.e.2.a 验收判定：
  - 通过项：A/B/C 三组各 20 轮日志齐全且命名规范（`/tmp/h1_2e2a_{A|B|C}_r1..r20.out`）。
  - 通过项：三组逐轮表与组级汇总字段完整，包含 `__ROUND_RC/__CMD_RC/PASS/recovered,failed/lock_timeout_hits/CRC32_MISMATCH_hits/__DD_ALIVE_BEFORE_RECOVER`。
  - 通过项：唯一主根因判定成立且可由对照数据直接支撑；B 组仅加 `DD_PID TERM+wait` 屏障即达到 `PASS=20/20`、`LOCK_TIMEOUT_ROUNDS=0`，显著优于 A 组 `18/20` 与 C 组 `15/20`。
  - 边界合规：仓库内 `tests/scripts/test_recovery_auto.sh` 未产生持久化改动，本轮交付集中在 `/tmp` 临时脚本与日志、`TASK.md` 追加反馈。
- 全局风险与技术债登记：
  - 当前“测试并发窗口主因”已完成因果分离，但尚缺锁路径字段级可观测证据（`meta_offset/owner_session/lock_epoch/wait_ms/timeout`）用于排除次级实现路径风险。
  - 非提权执行面仍可能触发 `shm_open failed: Permission denied`，后续 e.2.b 验收需继续固定为可访问 SHM 的执行口径。
- 调度动作：
  - `PLAN.md` 中 `H1.2.e.2.a` 由 `[ ]` 调整为 `[x]`，`H1.2.e.2` 保持 `[!]`，并推进至 `H1.2.e.2.b`。
  - 覆写 `TASK.md` 下发 `H1.2.e.2.b`：在不改变失败语义前提下补充 recover commit 锁路径可观测埋点并完成最小样本验证。
- 架构知识沉淀：
  - 本轮新增信息以对照实验与归因结论为主，未新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 51. 本轮 Supervisor 验收记录（2026-03-05 20:32 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 20:26:47 CST）与 Validator 报告（2026-03-05 20:30:17 CST），最终结论为 `通过`。
- H1.2.e.2.b 验收判定：
  - 通过项：观测补丁边界合规，变更集中在 `src/worker/s3_worker.cpp` 与 `src/tools/tachyon_recover.cpp` 的 `obs_v1` 字段扩展与只读锁快照，未改变返回码/错误码/重试策略/锁顺序。
  - 通过项：`obs_v1` 已稳定包含 `meta_offset/owner_session/lock_epoch/wait_ms/timeout`，最小样本 `N=3` 证据文件齐全（`/tmp/h1_2e2b_r1..r3.out`、`/tmp/h1_2e2b_r1..r3_obsgrep.out`）。
  - 通过项：锁路径覆盖成立，在 `recover_orphans_commit op=per_file_write_lock` 中同时命中“等待+成功+timeout”三路径（r1 命中 `timeout=1`，r2/r3 命中 `timeout=0`）。
  - 边界合规：`git diff --name-only -- src/worker/s3_worker.cpp src/tools/tachyon_recover.cpp` 与 Worker/Validator 报告一致，仅两目标文件发生本轮任务相关变更。
- 全局风险与技术债登记：
  - 运行面约束仍存在：沙箱执行面可复现 `shm_open failed: Permission denied`，后续 H1.2.e.2.c 取证需继续固定“可访问 `/dev/shm` 的执行面”。
  - 可观测语义风险：`recover_orphans_upload` 场景可见 `owner_session=0` 样本，当前判定为观测时序现象；若后续用于统计归因，需补充“0 值语义”说明以避免误读。
- 调度动作：
  - `PLAN.md` 中 `H1.2.e.2.b` 由 `[ ]` 调整为 `[x]`，`H1.2.e.2` 保持 `[!]`，并推进至 `H1.2.e.2.c`。
  - 覆写 `TASK.md` 下发 `H1.2.e.2.c`：基于 e.2.a + e.2.b 证据输出唯一根因判定与最小修复入口决策（脚本窗口 or 锁实现路径二选一）。
- 架构知识沉淀：
  - 本轮新增信息以观测字段补齐与验证证据为主，未新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 52. 本轮 Supervisor 验收记录（2026-03-05 20:47 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 20:30:00 CST）与 Validator 报告（2026-03-05 20:44:25 CST），最终结论为 `通过`。
- H1.2.e.2.c 验收判定：
  - 通过项：已完成三条基线检查并原样回填（含 `source tachyon.env` 空输出说明、目标 diff 范围与完整 diff 片段）。
  - 通过项：证据表满足结构化要求（>=8 条），且同时覆盖 `e.2.a`（A/B/C 对照）与 `e.2.b`（字段级观测）来源。
  - 通过项：唯一根因判定明确且排他性论证充分，结论为“测试脚本并发窗口主因”，并对“锁实现路径主因”给出 >=3 条反证。
  - 通过项：修复入口决策已二选一落到 `H2`，并给出最小补丁方案、回归命令与通过判据；同时明确“本轮不直接进入 H1.3”。
- 全局风险与技术债登记：
  - H2 尚未落地前，`recovery_auto` 在并发时序下仍存在间歇性 `commit lock timeout` 回归风险。
  - `obs_v1` 的 `owner_session=0` 语义仍需在后续统计文档中补充说明，避免误读为锁状态损坏。
- 调度动作：
  - `PLAN.md` 中 `H1.2.e.2.c` 由 `[ ]` 调整为 `[x]`，`H1.2.e.2` 由 `[!]` 调整为 `[x]`。
  - `H1.3` 调整为 `[!]`（等待 H2 的 20 轮零超时证据），并将下一执行任务切换至 `H2`。
  - 覆写 `TASK.md` 下发 H2：仅修改 `tests/scripts/test_recovery_auto.sh` 收敛并发窗口并完成 20 轮回归。
- 架构知识沉淀：
  - 本轮新增信息以根因归因与调度决策为主，未新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 53. 本轮 Supervisor 调度记录（2026-03-05 20:59 CST）
- 触发背景：人工指令“将 `S3Factory` 纳入未来 PLAN”。
- 上轮验收读取：`TASK.md` 尾部未出现新的 Worker 追加反馈；当前 `H2` 任务仍在执行窗口，验收状态维持“待回报”。
- 调度动作：
  - 已在 `PLAN.md` 新增 `Phase K`，并登记 `K1`：处理 `S3Factory` 事实弃用状态（`deprecated` 标注或删除二选一）。
  - `K1` 设为阻塞后置任务（依赖 `H2~H5` 收敛后执行），避免对当前长尾稳定性主线造成扰动。
  - 当前执行任务保持不变：继续推进 `H2`，不切换 `TASK.md` 目标。
- 全局风险与技术债登记：
  - 已补充“`S3Factory` 无调用导致的代码卫生风险”，后续在 `K1` 中统一收敛并提交影响面证据。
- 架构知识沉淀：
  - 本轮新增信息为工程债调度决策，不涉及新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 54. 本轮 Supervisor 验收记录（2026-03-05 21:32 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 21:16:20 CST）与 Validator 报告（2026-03-05 21:30:53 CST），最终结论为 `驳回（契约冲突阻塞）`。
- H2 验收判定：
  - 通过项：`tests/scripts/test_recovery_auto.sh` 已落地 `TERM+wait` 屏障、`__DD_BARRIER_APPLIED`/`__DD_ALIVE_BEFORE_RECOVER` marker 与 fail-fast；`bash -n` 返回 0。
  - 通过项：提权执行面 20 轮回归全部 `__CMD_RC=0`，坏信号（`Failed to acquire per-file lock for commit`、`Connection timed out`、`__DD_BARRIER_APPLIED=0`、`__DD_ALIVE_BEFORE_RECOVER=1`）均 0 命中。
  - 不通过项：原任务“Step3 输出与 Step1 第二条输出逐字一致”与“允许脚本改动”在字面上不可同时成立，当前快照表现为 Step3=Step1+`tests/scripts/test_recovery_auto.sh`，因此未满足旧口径。
- 全局风险与技术债登记：
  - 新增验收契约风险：若不先统一边界判定口径，将反复出现“技术通过但流程驳回”。
  - 运行面风险保持：沙箱下仍可能触发 `shm_open failed: Permission denied`，正式复验需固定可访问 `/dev/shm` 的执行面。
- 调度动作：
  - `PLAN.md` 中 `H2` 由 `[ ]` 调整为 `[!]`，并新增 `H2.a`（口径去歧义复验）与 `H2.b`（20 轮放行复验）。
  - `H1.3` 继续保持 `[!]`，等待 H2 分支完成后解锁。
  - 覆写 `TASK.md` 下发 `H2.a`，先收敛验收口径并给出可审计放行结论。
- 架构知识沉淀：
  - 本轮新增信息为验收流程与调度口径，不涉及新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 55. 本轮 Supervisor 决策记录（2026-03-05 21:43 CST）
- 触发背景：人工明确“边界一致性”的真实语义为“仅允许在 `Step1` 基线上新增 `tests/scripts/test_recovery_auto.sh`”，不要求与 `Step1` 文本逐字相同。
- 决策结论：
  - `H2` 直接放行：既有证据已满足技术验收（屏障/marker/fail-fast、`bash -n`、提权 20 轮全绿、坏信号 0 命中）。
  - `H2.a/H2.b` 调整为废弃分支（`[~]`），保留审计记录但不再执行重复复验。
  - `H1.3` 解除等待状态并切换为当前执行任务。
- 调度动作：
  - `PLAN.md`：`H2 -> [x]`，`H2.a/H2.b -> [~]`，`H1.3 -> [ ]`。
  - 覆写 `TASK.md` 下发 `H1.3`：要求提交边界一致性与旧 marker 兼容性证据。
- 架构知识沉淀：
  - 本轮变更属于验收口径澄清与调度状态切换，不涉及新增架构/协议规范，`DESIGN.md` 不追加。

## 56. 本轮 Supervisor 验收记录（2026-03-05 21:53 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 21:48:04 CST）与 Validator 报告（2026-03-05 21:50:46 CST），最终结论为 `驳回`。
- H1.3 验收判定：
  - 通过项：`recovery_auto` 在可访问 `/dev/shm` 的执行面可复现 `__CMD_RC=0`，并命中 `[Recovery-Auto] PASS`、`__DD_BARRIER_APPLIED=1`、`__DD_ALIVE_BEFORE_RECOVER=0`。
  - 通过项：边界一致性 R1/R2 成立；目标源码 diff 集合保持为 `src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`，未新增本轮触碰记录。
  - 不通过项：兼容证据缺项，`[Upload][FSYNC]` 与 `[Stats]` 未命中，`obs_v1|meta_offset=|owner_session=|lock_epoch=|wait_ms=|timeout=` 全部无命中。
  - 不通过项：当前证据无法证明“旧前缀 + obs_v1 同轨可审计”在 `H1.3` 用例内成立，未满足验收标准第 3 条。
- 全局风险与技术债登记：
  - 新增兼容证据风险：若不先识别“命令覆盖不足 vs marker 回归退化”的唯一根因，直接重跑将重复失败且无法指导 H3/H4。
  - 运行面约束维持：沙箱执行仍可能触发 `shm_open failed: Permission denied`，正式复验须固定可访问 `/dev/shm` 的执行面。
- 调度动作：
  - `PLAN.md` 中 `H1.3` 由 `[ ]` 调整为 `[!]`，并新增 `H1.3.a`（缺失 marker 诊断）与 `H1.3.b`（基于诊断的最小收口）分支。
  - `TASK.md` 下一派工切换至 `H1.3.a`，先做静态+运行态根因诊断，不直接进入功能修补。
- 架构知识沉淀：
  - 本轮新增信息以验收证据与调度分支调整为主，未新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 57. 本轮 Supervisor 验收记录（2026-03-05 22:45 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 22:22:06 CST）与 Validator 报告（2026-03-05 22:42:00 CST），最终结论为 `通过`。
- H1.3.b 验收判定：
  - 通过项：已完成基线/静态/构建/CRC 护栏/5 轮烟测完整回填，提交判定唯一且为“建议提交=是”。
  - 通过项：已存在且仅存在 1 个原子提交，提交哈希 `dc3ef20`，提交文件仅 `src/shim/shim.cpp`。
  - 通过项：语义链路满足“写前 UNKNOWN、写后 VALID”，并经 validator 复现实验确认。
  - 通过项：运行后边界复核成立，未出现任务边界外代码改动。
- Proposal 对齐复核：
  - 已复核 `proposal.md`，当前动作属于 Proposal 5.2 一致性护栏收口与 Phase H 长尾治理前置，不偏离既定方向。
- 全局风险与技术债登记：
  - 环境风险保持：沙箱执行面仍可能出现 `shm_open failed: Permission denied`，后续 H3/H4/H5 回归需固定在可访问 `/dev/shm` 的执行面。
  - 长尾风险保持：`recover commit` 竞争窗口尚未通过“有限重试+退避”策略收敛，H3 仍是当前主阻塞项。
- 调度动作：
  - `PLAN.md` 已更新：`H1 -> [x]`、`H1.3 -> [x]`、`H1.3.b -> [x]`；`H1.3.a` 归档为 `[~]`；下一执行入口切换至 `H3`。
  - 覆写 `TASK.md` 下发 H3：在 `recover commit` 路径实施最小“有限重试 + 退避”补丁并提交 20 轮回归证据。
- 架构知识沉淀：
  - 本轮新增信息以验证闭环与调度状态迁移为主，未新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 58. 本轮 Supervisor 验收记录（2026-03-05 23:36 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 23:12:28 CST）与 Validator 报告（2026-03-05 23:22:28 CST），最终结论为 `驳回`。
- H3（H3.a + H3.b）验收判定：
  - 通过项：`cmake --build build --target tachyon_recover -j` 通过；20 轮 `test_recovery_auto.sh` 全部 `RC=0` 且命中 `[Recovery-Auto] PASS`；未出现 `recover-orphans summary: recovered=0, failed=1`。
  - 通过项：本轮补丁已在 `recover commit` 路径实现“仅 ETIMEDOUT 触发”的有限重试与退避，静态字段包含 `retry_idx/retry_max/backoff_ms/wait_ms/timeout`。
  - 不通过项：`H3.a` 兼容证据不完整，20 轮统计中 `[Upload][FSYNC]=0`、`[Stats]=0`、`obs_v1=0`，且 `meta_offset/owner_session/lock_epoch/wait_ms/timeout` 未形成运行态命中证据。
  - 不通过项：当前证据无法排除“采集盲区导致的假缺失”，故不得按功能通过直接放行 H3。
- 全局风险与技术债登记：
  - 证据口径风险：当前回归采集面未覆盖 marker 输出源，继续盲目重跑会重复出现“功能全绿但证据缺口”。
  - 覆盖风险：20 轮未触发锁超时分支，有限重试/退避的运行态收敛样本仍不足。
- 调度动作：
  - `PLAN.md` 中 `H3` 与 `H3.a` 调整为 `[!]`，并新增 `H3.a.1`（映射诊断）与 `H3.a.2`（采集收口）分支后再进入 `H3.b`。
  - 覆写 `TASK.md` 下发 `H3.a.1`：先完成“命令覆盖 -> 输出源 -> marker 产出”映射与唯一根因判定，不直接继续补丁重跑。
- 架构知识沉淀：
  - 已将“兼容 marker 采集契约（多输出源对齐 + 最低命中门槛）”提炼追加到 `DESIGN.md`，作为后续 H3/H4 验收共用约束。

## 59. 本轮 Supervisor 验收记录（2026-03-05 23:42 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 23:32:07 +0800）与 Validator 报告（2026-03-05 23:36:58 +0800），最终结论为 `驳回`。
- H3.a.1 验收判定：
  - 通过项：已给出三类 marker（`[Upload][FSYNC]`、`[Stats]`、`obs_v1`）的“输出位置 + 触发条件 + 输出通道”映射，且可由源码与脚本复核。
  - 通过项：已完成最小样本运行并回填检索结果（`__H3A1_SINGLE_RC=1`，主输出与 worker 日志均无 marker 命中）。
  - 不通过项：唯一根因判定证据不足；最小样本在 `READY` 前即出现 `shm_open failed: Permission denied`，无法排除“运行未触发”因素。
  - 不通过项：缺少 `TACHYON_LOCK_OBS_ENABLE` 前置留证，无法排除 `obs_v1` 开关未启用这一独立原因。
- 全局风险与技术债登记：
  - 环境阻塞风险：若 `/dev/shm` 权限未达标，继续执行 H3.a.2/H3.b 仅会产出“功能未触发”的假阴性。
  - 证据唯一性风险：在“输出源盲区 + 开关状态未知 + 环境阻塞”三因素未拆解前，不得将 marker=0 固化为单一根因。
- 调度动作：
  - `PLAN.md` 中 `H3.a.1` 由 `[ ]` 调整为 `[!]`，并拆分 `H3.a.1.a`（证据前置）与 `H3.a.1.b`（唯一归因）；`H3.a.2`、`H3.b` 同步维持阻塞依赖。
  - 覆写 `TASK.md` 下发 `H3.a.1.a`：先固定 `TACHYON_LOCK_OBS_ENABLE`、多输出源联合采集与独立 `tachyon_recover stats` 留档，再判定是否 `BLOCKED_ENV`。
- 架构知识沉淀：
  - 已将“marker 输出源映射 + 证据前置三联检查（开关值/多通道采集/环境阻塞）”提炼追加到 `DESIGN.md`，作为 H3.a 后续轮次的固定前置约束。

## 60. 本轮 Supervisor 决策记录（2026-03-05 23:49 CST）
- 触发背景：人工明确“与共享内存有关的都必须提权执行”。
- 决策结论：
  - 自本轮起，凡涉及 `/dev/shm`、`shm_open`、`TACHYON_SHM_NAME`、`test_recovery_auto.sh` 的命令，统一要求提权执行；非提权证据不计入验收。
  - 将 `/dev/shm` 读写探针（`__SHM_RW_PROBE`）设为 H3.a 证据前置硬门槛；若探针失败需先切换提权执行面。
  - 若提权后仍出现 `shm_open failed: Permission denied`，统一按 `BLOCKED_ENV` 回写阻塞，不得继续做功能根因归因。
- 调度动作：
  - 已同步更新 `PLAN.md` 的 `H3.a.1.a` 描述，明确“共享内存相关命令必须提权执行”。
  - 已覆写 `TASK.md`，新增 `__SHM_RW_PROBE` 前置留证与提权执行面硬要求。
- 架构知识沉淀：
  - 已在 `DESIGN.md` 新增“共享内存提权执行硬规则”，作为 H3~H5 阶段统一约束。

## 61. 本轮 Supervisor 验收记录（2026-03-06 11:43 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-05 23:53:50 CST）与 Validator 报告（2026-03-05 23:56:23 CST），最终结论为 `通过`。
- H3.a.1.a 验收判定：
  - 通过项：已回填 `__OBS_ENABLE=<UNSET>` 与 `__SHM_RW_PROBE=1`，满足“开关留证 + SHM 可访问性”前置要求。
  - 通过项：最小样本运行成功，`__H3A1A_SINGLE_RC=0` 且主输出包含 `[Recovery-Auto] PASS`。
  - 通过项：已执行多输出源联合采集（`/tmp/h3a1a_single.out` + `__LOG_DIR`），并回填 marker 命中结果；本轮仅命中 `[Recovery-Auto] PASS`，未命中 `[Upload][FSYNC]/obs_v1/shm_open failed`。
  - 通过项：已独立留档 `tachyon_recover stats`（`__H3A1A_STATS_RC=0`），并命中 `[Stats]` 输出。
  - 通过项：已输出且仅输出一个前置判定标签 `READY_FOR_H3A1B`。
  - 通过项：本轮未见 Worker 越界修改业务代码证据（按 Worker/Validator 边界复核结论）。
- 全局风险与技术债登记：
  - 证据充分性风险仍在：`[Upload][FSYNC]` 与 `obs_v1(meta_offset/owner_session/lock_epoch/wait_ms/timeout)` 尚未形成运行态命中，当前仅可支持“进入唯一归因”，不足以直接放行 `H3.a.2/H3.b`。
  - 工作区边界风险仍在：存在历史业务代码脏改（`src/tools/tachyon_recover.cpp`），后续轮次需继续执行“时间戳 + 目标文件 diff”边界监控。
- 调度动作：
  - `PLAN.md` 中 `H3.a.1.a` 由 `[ ]` 调整为 `[x]`，`H3.a.1` 维持 `[!]` 并推进到 `H3.a.1.b`。
  - `PROJECT_STATUS.md` 已同步更新状态摘要与 Phase H 优先链路，执行入口切换为 `H3.a.1.b`。
  - 覆写 `TASK.md` 下发 `H3.a.1.b`：基于统一证据输出唯一根因（三选一）并给出 `H3.a.2` 单路径收口方案。
- 架构知识沉淀：
  - 本轮反馈以证据核验与调度推进为主，未新增架构/协议级设计结论，`DESIGN.md` 不追加。

## 62. 本轮 Supervisor 验收记录（2026-03-06 12:01 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 11:48:07 CST）与 Validator 报告（2026-03-06 11:58:31 CST），最终结论为 `驳回`。
- H3.a.1.b 验收判定：
  - 通过项：已在三选一范围内完成排他分析，并输出且仅输出 `ROOT_CAUSE=COLLECTOR_BLIND_SPOT`。
  - 通过项：已给出 `H3.a.2` 单路径收口方案（命令顺序、marker 预期、放行判据、失败回写规则齐全）。
  - 通过项：边界复核未发现本轮新增业务代码改动（以 Worker/Validator 共同结论为准）。
  - 不通过项：首条验收“前置证据实值回填”未满足，`TASK.md` 中未出现 `__OBS_ENABLE`、`__SHM_RW_PROBE`、`__H3A1A_SINGLE_RC`、`__H3A1A_STATS_RC` 的锚定实值与 `READY_FOR_H3A1B` 来源证据。
  - 不通过项：`OBS_SWITCH_DISABLED` 的排除仍缺本轮直接 marker 佐证，存在“文本提及替代证据”的伪通过风险。
- 全局风险与技术债登记：
  - 证据可信度风险：若不先补齐实值 marker，后续 `H3.a.2/H3.b` 的放行基础不成立。
  - 归因稳定性风险：当前虽有 SHM 名错位证据支持 `COLLECTOR_BLIND_SPOT`，但缺少开关与前置 marker 的同轮锚定，唯一归因尚不可审计闭环。
- 调度动作：
  - `PLAN.md` 已将 `H3.a.1.b` 由 `[ ]` 调整为 `[!]`，并新增 `H3.a.1.b.1`（补前置实值证据）与 `H3.a.1.b.2`（基于实值证据重提唯一归因）两级分支。
  - 关键路径更新为 `H3.a.1.a -> H3.a.1.b.1 -> H3.a.1.b.2 -> H3.a.2 -> H3.b -> H4 -> H5 -> H6`。
  - `TASK.md` 下一派工切换为 `H3.a.1.b.1`，限定“仅补证据、不改业务代码”。
- 架构知识沉淀：
  - 本轮反馈以验收证据缺口与流程收口为主，不涉及新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 63. 本轮 Supervisor 验收记录（2026-03-06 12:28 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 12:14:21 +0800）与 Validator 报告（2026-03-06 12:25:46 +0800），最终结论为 `通过`。
- H3.a.1.b.1 验收判定：
  - 通过项：`TASK.md` 已回填并锚定实值 marker：`__OBS_ENABLE=<UNSET>`、`__SHM_RW_PROBE=1`、`__H3A1A_SINGLE_RC=0`、`__H3A1A_STATS_RC=1`，且有 `rg -n` 行号自检证据。
  - 通过项：前置判定标签满足“二选一且仅一项”，本轮为 `BLOCKED_ENV`，并附 `BLOCKED_ENV_REASON=H3A1A_STATS_RC_NONZERO`。
  - 通过项：边界复核显示 Worker 本轮仅追加 `TASK.md` 反馈，未新增业务代码改动；既有脏改按历史快照延续处理。
  - 说明项：Worker 回填的部分命令文本存在转录异常（如空参数显示），但 Validator 在提权执行面复跑后得到一致关键结果，不构成本轮阻断。
- 全局风险与技术债登记：
  - 根因未闭环风险：`__H3A1A_STATS_RC=1` + `Invalid Shared Memory Magic` 仅说明当前 stats 口径异常，尚未在“三选一”框架内完成排他归因。
  - 证据一致性风险：后续轮次须继续要求“命令文本与执行实况一致”以降低审计噪声。
- 调度动作：
  - `PLAN.md` 已更新：`H3.a.1.b.1` 由 `[ ]` 调整为 `[x]`，并将执行入口推进到 `H3.a.1.b.2`（保持 `H3.a.2/H3.b` 阻塞依赖不变）。
  - `TASK.md` 下一派工切换为 `H3.a.1.b.2`：基于已锚定实值证据完成三选一排他归因，并输出 `H3.a.2` 单路径收口方案。
- 架构知识沉淀：
  - 本轮反馈以证据补齐与流程推进为主，不涉及新增架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 64. 本轮 Supervisor 验收记录（2026-03-06 13:49 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 16:52:00 +0800）与 Validator 报告（2026-03-06 13:42:35 +0800），最终结论为 `通过`。
- H3.a.1.b.2 验收判定：
  - 通过项：已回填 6 条固定证据基线（`__OBS_ENABLE=<UNSET>`、`__SHM_RW_PROBE=1`、`__H3A1A_SINGLE_RC=0`、`__H3A1A_STATS_RC=1`、`BLOCKED_ENV_REASON=H3A1A_STATS_RC_NONZERO`、`Invalid Shared Memory Magic`）。
  - 通过项：已提交三选一排他判定表并且仅输出一个根因标签：`ROOT_CAUSE=ENV_BLOCKED`。
  - 通过项：已给出 `H3.a.2` 单路径收口方案（命令顺序、目标 marker、放行判据、失败单标签回写规则齐全）。
  - 通过项：边界复核已回填 `git status --short`；本轮 Worker 仅追加 `TASK.md`，未新增业务代码改动。
- 全局风险与技术债登记：
  - 环境阻塞风险仍为主阻塞：当前证据链显示 `stats` 通路可触达但对象格式/命名一致性异常，必须继续在提权执行面完成 `H3.a.2` 单路径复验。
  - 工作区历史脏改仍存在（含 `src/tools/tachyon_recover.cpp`），后续轮次继续执行边界监控，避免误将历史改动计入当轮交付。
- 调度动作：
  - `PLAN.md` 已更新：`H3.a.1`、`H3.a.1.b`、`H3.a.1.b.2` 调整为 `[x]`，`H3.a.2` 由 `[!]` 解锁为 `[ ]`，作为下一执行入口。
  - `TASK.md` 下一派工切换为 `H3.a.2`：按既定单路径在提权执行面完成最小复验并补齐 marker 证据；失败仅允许回写 `BLOCKED_ENV`。
- 架构知识沉淀：
  - 已将 `H3.a.1.b.2` 的排他归因与 `H3.a.2` 单路径执行契约提炼追加至 `DESIGN.md`，作为后续 H3/H4 轮次共用约束。

## 65. 本轮 Supervisor 验收记录（2026-03-06 14:22 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 14:13:27 +0800）与 Validator 报告（2026-03-06 14:18:49 +0800），最终结论为 `驳回`。
- H3.a.2 验收判定：
  - 通过项：已提供提权执行面的关键返回码留证（`__PREP_RC=0`、`__H3A2_SINGLE_RC=0`、`__H3A2_STATS_RC=1`）。
  - 通过项：失败回写纪律满足要求，Worker 仅回写单一阻塞标签 `BLOCKED_ENV`；边界复核未观察到新增业务代码改动。
  - 不通过项：`tachyon_recover stats` 返回 `RC=1` 且报错 `Invalid Shared Memory Magic`，未满足放行前提。
  - 不通过项：三类兼容 marker（`[Upload][FSYNC]`、`[Stats]`、`obs_v1(meta_offset/owner_session/lock_epoch/wait_ms/timeout)`）均未命中，无法为 `H3.b` 提供放行证据。
- 全局风险与技术债登记：
  - 环境阻塞仍是主风险：当前迹象显示 `test_recovery_auto` 与 `tachyon_recover stats` 可能未稳定落在同一有效 SHM 视图，导致 stats/marker 证据链断裂。
  - 审计噪声风险延续：工作区存在历史业务代码脏改（含 `src/tools/tachyon_recover.cpp`），后续轮次仍需坚持“仅增量归因”边界复核。
- 调度动作：
  - `PLAN.md` 已更新：`H3.a.2` 由 `[ ]` 调整为 `[!]`，并新增 `H3.a.2.a`（SHM 名称/段生命周期一致性诊断）与 `H3.a.2.b`（基于诊断结论的单路径复验）分支。
  - 当前关键路径切换为 `H3.a.2.a -> H3.a.2.b -> H3.b`，避免在证据口径失配状态下盲目重跑。
  - `TASK.md` 下一派工切换为 `H3.a.2.a`：先在提权执行面完成 SHM 一致性归因，再决定是否恢复到 marker 补齐复验。
- 架构知识沉淀：
  - 本轮反馈以阻塞归因与执行面一致性诊断为主，未新增大段架构/协议设计结论，`DESIGN.md` 暂不追加。

## 66. 本轮 Supervisor 调度记录（2026-03-06 14:27 CST）
- 触发背景：人工确认“升级 H3.a.2.a 诊断覆盖”，避免再次出现“结论可判定但不可消解”的循环阻塞。
- 上轮验收读取：
  - `TASK.md` 尾部当前无新增 Worker/Validator 追加反馈；上一轮有效结论维持 `H3.a.2` 驳回与 `BLOCKED_ENV` 阻塞。
- 调度动作：
  - `PLAN.md` 已强化 `H3.a.2.a` 任务描述：要求三阶段 `/dev/shm` 快照（`pre/post_recovery/post_stats`）+ worker 运行态 SHM 证据 + 单标签决策矩阵。
  - 覆写 `TASK.md` 下发增强版 `H3.a.2.a`：在原有提权单路径基础上，新增 inode/size/mtime 快照对照、worker 日志 SHM 锚点与“子因判定矩阵”硬门槛。
  - 目标保持不变：先锁定唯一子因（`SHM_NAME_MISMATCH` / `SEGMENT_LIFECYCLE_GAP` / `STATS_VIEW_DRIFT`）再进入 `H3.a.2.b`，禁止直接补丁或盲目重跑补绿。
- 全局风险与技术债登记：
  - 若不补齐三阶段快照与运行态锚点，`SEGMENT_LIFECYCLE_GAP` 与 `STATS_VIEW_DRIFT` 仍可能被混判，导致阻塞反复复现。
- 架构知识沉淀：
  - 本轮仅为任务诊断口径加严，不涉及新增架构/协议设计结论，`DESIGN.md` 不追加。

## 67. 本轮 Supervisor 调度记录（2026-03-06 14:33 CST）
- 触发背景：人工要求“将 `TASK.md` 的审查发现落地”，并把更新同步到 Supervisor 记录，确保调度链路与任务正文一致。
- 上轮验收读取：
  - `TASK.md` 尾部无新增 Worker/Validator 反馈；当前有效状态维持 `H3.a.2 -> [!]`，执行入口仍为 `H3.a.2.a`。
- 调度动作：
  - 已覆写 `TASK.md`（增强版 `H3.a.2.a`），新增 `__SHM_RW_PROBE` 前置硬门槛，防止非有效提权执行面证据进入验收。
  - 已将 worker 日志定位从“latest 推断”改为“pre/post 目录差集绑定本轮新增目录”，降低跨轮日志串扰风险。
  - 已补充三类 `MATRIX_*` 的可执行判定规则，并将“证据不完整”显式分流为 `H3A2A_EVIDENCE_COMPLETE=0` + `H3A2A_SUBCAUSE=INSUFFICIENT_EVIDENCE`，避免被迫三选一误判。
  - 已在 marker 扫描步骤加入 `__RG_RC` 留证并规避 grep 返回码中断，保证失败样本也可完整回填。
- 全局风险与技术债登记：
  - 若后续仍出现 `__WORKER_LOG_MISSING=1` 或 `__H3A2A_LOG_DIR=<UNSET>`，应优先视为证据链断裂而非功能根因，避免再次进入错误归因循环。
- 架构知识沉淀：
  - 本轮改动为任务执行与验收口径加固，不涉及新增架构/协议设计结论，`DESIGN.md` 不追加。

## 68. 本轮 Supervisor 验收记录（2026-03-06 14:52 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 14:39:52 +0800）与 Validator 报告（2026-03-06 14:47:40 +0800），最终结论为 `通过`。
- H3.a.2.a 验收判定：
  - 通过项：提权执行面关键 marker 回填完整（`__SHM_RW_PROBE=1`、`__ENV_TACHYON_SHM_NAME=<UNSET>`、`__H3A2A_SINGLE_RC=0`、`__H3A2A_STATS_FIXED_RC=1`、`__H3A2A_STATS_DEFAULT_RC=1`）。
  - 通过项：三阶段快照与差异文件齐全，`POST_RECOVERY -> POST_STATS` 未观察到同名段 inode 变化，支持“段生命周期稳定”结论。
  - 通过项：worker 运行态 SHM 证据齐全（`__H3A2A_LOG_DIR` 已锚定，未命中 `__WORKER_LOG_MISSING=1`），且 marker 扫描文件包含 `__RG_RC=0`。
  - 通过项：判定矩阵唯一命中成立（`H3A2A_EVIDENCE_COMPLETE=1`、`MATRIX_NAME_MISMATCH=0`、`MATRIX_LIFECYCLE_GAP=0`、`MATRIX_STATS_VIEW_DRIFT=1`），并输出单一决策 `H3A2A_DECISION=READY_FOR_H3A2B`。
- 全局风险与技术债登记：
  - `H3.a` 主阻塞尚未解除：当前仅完成子因定位，尚未在“运行态 SHM 名称对齐”后拿到 `[Upload][FSYNC]`、`[Stats]`、`obs_v1(...)` 的同轮命中证据。
  - 审计边界风险延续：工作区历史业务代码脏改（含 `src/tools/tachyon_recover.cpp`）仍在，后续轮次继续执行“仅增量归因”边界监控。
- 调度动作：
  - `PLAN.md` 已更新：`H3.a.2.a` 由 `[ ]` 调整为 `[x]`，`H3.a.2` 维持 `[!]`，执行入口切换至 `H3.a.2.b`。
  - 覆写 `TASK.md` 下发 `H3.a.2.b`：按 `H3.a.2.a` 最小消解动作，先从本轮 `recovery_auto` 提取 `__SHM_NAME` 并对齐 `TACHYON_SHM_NAME`，再执行 `stats` 与 marker 单路径复验。
- 架构知识沉淀：
  - 已将 `H3.a.2.a` 的“证据完整性门槛 + 三位判定矩阵 + H3.a.2.b 对齐复验契约”提炼追加到 `DESIGN.md`，作为 H3/H4 后续轮次复用约束。

## 69. 本轮 Supervisor 验收记录（2026-03-06 15:17 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 15:04:28 +0800）与 Validator 报告（2026-03-06 15:14:37 +0800），最终结论为 `通过（任务完成但阻塞维持）`。
- H3.a.2.b 验收判定：
  - 通过项：提权执行面关键 marker 回填完整（`__SHM_RW_PROBE=1`、`__ENV_TACHYON_SHM_NAME=<UNSET>`、`__H3A2B_SINGLE_RC=0`、`__H3A2B_RUNTIME_SHM_NAME=<runtime_shm>`、`__H3A2B_STATS_ALIGNED_RC=1`、`__H3A2B_STATS_DEFAULT_RC=1`）。
  - 通过项：日志绑定证据有效，`__H3A2B_LOG_DIR` 已锚定且未出现 `__H3A2B_LOG_DIR=<UNSET>`/`__WORKER_LOG_MISSING=1`。
  - 通过项：marker 扫描证据齐全（`__RG_RC=0`），可审计判定三类 marker 未命中。
  - 通过项：决策文件满足“唯一标签”约束，`H3A2B_EVIDENCE_COMPLETE=1`、`H3A2B_DECISION=BLOCKED_ENV`、`H3A2B_SUBCAUSE=ALIGNED_STATS_FAILED`。
  - 不放行项：对齐与默认两条 `stats` 路径均报 `Error: Invalid Shared Memory Magic! (Is it formatted?)`，未满足 `READY_FOR_H3B` 前提。
- 全局风险与技术债登记：
  - 阻塞主因收敛为 `ALIGNED_STATS_FAILED`，并伴随 `Invalid Shared Memory Magic` 稳定复现；说明问题已从“SHM 名称对齐”收敛到“段格式化/attach-create/初始化时序”层面。
  - 兼容证据风险仍在：`[Upload][FSYNC]`、`[Stats]`、`obs_v1(...)` 三件套未形成同轮命中，`H3.b` 继续冻结。
  - 工作区历史业务脏改（含 `src/tools/tachyon_recover.cpp`）仍存在，后续轮次保持“仅增量归因”边界监控。
- 调度动作：
  - `PLAN.md` 已更新：`H3.a.2.b` 标记为 `[x]`，并新增 `H3.a.2.c` 作为下一执行入口；`H3.a/H3/H3.b` 维持 `[!]` 阻塞态。
  - `TASK.md` 下一派工切换为 `H3.a.2.c`：限定“仅诊断不改业务代码”，在提权执行面锁定 `Invalid Shared Memory Magic` 唯一根因并回填最小消解动作。
- 架构知识沉淀：
  - 本轮反馈以阻塞归因与执行证据闭环为主，不含新增架构/协议设计稿，`DESIGN.md` 不追加。

## 70. 本轮 Supervisor 调度记录（2026-03-06 15:28 CST）
- 触发背景：人工明确要求“给下一轮 Worker 更多自主性，尽快解决当前阻塞”。
- 调度策略调整：
  - 将 `H3.a.2.c` 从“纯诊断任务”升级为“同轮闭环任务”：允许 Worker 在根因唯一且证据充分时，直接实施最小补丁并同轮复验。
  - 仍保留硬约束：提权执行面、唯一根因标签、最小改动边界（文件数上限与目标文件白名单）、唯一决策标签。
- 任务总线更新：
  - 已覆写 `TASK.md`，新增 `H3A2C_PATCH_APPLIED=<0|1>` 与“修复前后对比留证”要求。
  - 若证据不足仍必须回写 `BLOCKED_ENV`，并附“下一步最小动作”，禁止泛化为“继续排查”。
- 风险控制：
  - 自主性提升不等于放开边界：禁止大范围重构、禁止硬编码绕过、禁止任务外改动；Validator 仍按高风险闸门执行一票否决。

## 71. 本轮 Supervisor 验收记录（2026-03-06 15:59 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 15:42:13 CST）与 Validator 更正报告（2026-03-06 15:58:12 CST），最终结论为 `需人工复核（功能通过，审计未闭环）`。
- H3.a.2.c 验收判定：
  - 通过项：同轮证据与运行结果满足放行硬门槛（`H3A2C_EVIDENCE_COMPLETE=1`、`H3A2C_ROOT_CAUSE=FORMAT_ENTRY_MISSING`、`H3A2C_DECISION=READY_FOR_H3B`、`__H3A2C_STATS_ALIGNED_RC=0`、`__H3A2C_ALIGNED_MAGIC_CLEARED=1`）。
  - 通过项：提权复验中 aligned/default `stats` 均 `RC=0`，`Invalid Shared Memory Magic` 不再复现于 aligned 路径。
  - 不放行项：`src/tools/tachyon_recover.cpp` 当前差异同时包含 creator 分支格式化修复与 `recover_orphans_commit` retry/obs 改动，`TASK.md` 未完成同文件 hunk 的来源归属与提交映射闭环。
  - 不放行项：按 Validator 更正意见，风险焦点为“可审计映射缺口”而非“必须回退代码”。
- 全局风险与技术债登记：
  - 新增审计封板风险：若继续在未封板状态推进 H3.b，将导致后续验收无法区分“本轮新增改动”与“前序遗留差异”。
  - 边界风险延续：当前工作区仍有历史业务脏改（`src/tools/tachyon_recover.cpp`），需继续执行“仅增量归因”策略。
- 调度动作：
  - `PLAN.md` 已更新：`H3.a.2.c` 调整为 `[!]`（`AUDIT_SEAL_PENDING`），新增下一入口 `H3.a.2.d`（审计封板任务），`H3.b` 继续阻塞依赖 `H3.a.2.d`。
  - `TASK.md` 下一派工切换为 `H3.a.2.d`：不回退代码，先完成 hunk 来源归属、封板证据与最小复验，再输出唯一放行结论。
- 架构知识沉淀：
  - 已将“Recover creator 分支格式化先行契约”与“同文件多主题差异的审计封板规则”提炼追加到 `DESIGN.md`，供 H3/H4 后续轮次复用。

## 72. 本轮 Supervisor 验收记录（2026-03-06 16:22 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 16:18:09 +0800）与 Validator 报告（2026-03-06 16:20:29 +0800），最终结论为 `通过`。
- H3.a.2.d 验收判定：
  - 通过项：必交证据文件齐全，且 `h3a2d_hunk_map.out` 对 `src/tools/tachyon_recover.cpp` 当前 diff 完成 4/4 hunk 唯一归属。
  - 通过项：仅回填一个 `H3A2D_SEAL_MODE=B`，并落地到 `SEAL_MODE=ANNOTATED_SEAL`，流程一致性校验通过。
  - 通过项：最小复验满足放行门槛（`__H3A2D_STATS_ALIGNED_RC=0`、`__H3A2D_STATS_DEFAULT_RC=0`、`__H3A2D_ALIGNED_MAGIC_CLEARED=1`）。
  - 通过项：决策字段满足封板契约（`H3A2D_RELEASE_DECISION=READY_FOR_H3B`，`RELEASE_DECISION=SEALED_BLOCKED`）。
- 全局风险与技术债登记：
  - `COMMIT_CREATED=0`，当前仍为封板态（非提交态）；后续 `H3.b` 需持续执行“同文件增量归因”，避免审计边界再次混叠。
  - `stats` 验证仍依赖提权执行面（`/dev/shm` 权限）；未提权环境会出现 `shm_open failed: Permission denied` 假阴性。
- 调度动作：
  - `PLAN.md` 已更新：`H3.a.2.d`、`H3.a.2.c`、`H3.a.2`、`H3.a` 标记为 `[x]`，`H3.b` 由 `[!]` 解锁为 `[ ]`，并切换为下一执行入口。
  - `TASK.md` 下一派工切换为 `H3.b`：实施 recover commit 路径“仅 ETIMEDOUT 触发”的有限重试 + 退避最小补丁并完成 20 轮收敛验证。
- 架构知识沉淀：
  - 本轮以封板验收与调度推进为主，未新增架构/协议设计结论，`DESIGN.md` 不追加。

## 73. 本轮 Supervisor 验收记录（2026-03-06 16:59 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 16:52:58 +0800）与 Validator 报告（2026-03-06 16:56:37 +0800），最终结论为 `通过`。
- H3.b 验收判定：
  - 通过项：必交证据文件齐全（`/tmp/h3b_git_status_pre.out`、`/tmp/h3b_diff_pre.out`、`/tmp/h3b_build.out`、`/tmp/h3b_rounds.out`、`/tmp/h3b_marker_scan.out`、`/tmp/h3b_decision.out`）。
  - 通过项：20 轮收敛验证达标（`H3B_TOTAL_ROUNDS=20`、`H3B_PASS_ROUNDS=20`、`H3B_FAIL_ROUNDS=0`），且 marker 同轮命中成立（`__MARKER_SAME_RUN_COMPLETE=1`）。
  - 通过项：`H3B_ETIMEDOUT_RETRY_ONLY=1` 已回填，语义满足“仅 `ETIMEDOUT` 触发重试，非 `ETIMEDOUT` 保持 fail-fast”。
  - 通过项：边界复核通过，本轮无新增业务代码改动（`ACTUAL_CHANGED_FILES=NONE`），决策为 `H3B_RELEASE_DECISION=READY_FOR_H4`。
- 全局风险与技术债登记：
  - 验证执行面对 `/dev/shm` 权限敏感：沙箱内可复现 `shm_open failed: Permission denied`，正式验收仍需以提权执行面证据为准。
  - `H4/H5` 尚未完成，`timeout/lease` 参数与长尾门禁尚未形成稳定阈值基线。
- 调度动作：
  - `PLAN.md` 已更新：`H3` 与 `H3.b` 标记为 `[x]`，执行入口推进为 `H4`。
  - `TASK.md` 下一派工切换为 `H4`：复核并调优 `timeout/lease` 参数，提交参数依据与回归证据后再决定是否放行 `H5`。
- 架构知识沉淀：
  - 已将 H3.b 的“仅 `ETIMEDOUT` 触发重试 + 20 轮收敛证据口径 + H4 约束”提炼追加至 `DESIGN.md`。

## 74. 本轮 Supervisor 验收记录（2026-03-06 17:30 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 17:18:22 +0800）与 Validator 报告（2026-03-06 17:27:14 +0800），最终结论为 `通过`。
- H4 验收判定：
  - 通过项：必交证据文件齐全（`/tmp/h4_git_status_pre.out`、`/tmp/h4_diff_pre.out`、`/tmp/h4_timeout_lease_audit.out`、`/tmp/h4_build.out`、`/tmp/h4_rounds.out`、`/tmp/h4_timeout_stats.out`、`/tmp/h4_decision.out`）。
  - 通过项：业务代码改动范围符合边界，仅涉及 `src/tools/tachyon_recover.cpp` 与 `src/worker/s3_worker.cpp`（另有 `TASK.md` 追加）；`src/core/per_file_rwlock.hpp` 无改动。
  - 通过项：20 轮回归达标（`H4_TOTAL_ROUNDS=20`、`H4_PASS_ROUNDS=20`、`H4_FAIL_ROUNDS=0`），且超时命中为 0（`H4_TIMEOUT_HITS_COMMIT=0`、`H4_TIMEOUT_HITS_PRECHECK=0`）。
  - 通过项：语义边界保持（`H4_ETIMEDOUT_RETRY_ONLY_PRESERVED=1`），未放宽到非 `ETIMEDOUT` 重试。
  - 通过项：提交与封板字段一致且有效（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`COMMIT_HASH=N/A`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=src/tools/tachyon_recover.cpp,src/worker/s3_worker.cpp`、`RELEASE_DECISION=SEALED_BLOCKED`）。
- 全局风险与技术债登记：
  - 环境耦合风险持续：沙箱执行面可稳定复现 `shm_open failed: Permission denied`，后续 `H5/H6` 验收仍需固定在可访问 `/dev/shm` 的提权执行面。
  - 流程风险可控：当前为“已封板未提交”状态（`SEALED_BLOCKED`），下一轮仍需坚持边界留证与 hunk 归因，避免多主题差异再次混叠。
- 调度动作：
  - `PLAN.md` 已更新：`H4` 标记为 `[x]`，执行入口推进到 `H5`。
  - `TASK.md` 已覆写下发 `H5`：建立长尾门禁回归脚本化，形成“功能通过 + 分位延迟阈值 + timeout 频率阈值”统一放行准则。
- 架构知识沉淀：
  - 本轮新增信息以参数调优验收与流程推进为主，未出现大段新架构/协议规范，`DESIGN.md` 不追加。

## 75. 本轮 Supervisor 验收记录（2026-03-06 18:14 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 18:04:57 CST）与 Validator 报告（2026-03-06 18:11:36 CST），最终结论为 `通过`。
- H5.a/H5.b/H5.c 验收判定：
  - 通过项：必交证据文件齐全（`/tmp/h5abc_git_status_pre.out`、`/tmp/h5abc_diff_pre.out`、`/tmp/h5abc_env_contract.out`、`/tmp/h5abc_build.out`、`/tmp/h5abc_default_run.out`、`/tmp/h5abc_override_run.out`、`/tmp/h5abc_marker_scan.out`、`/tmp/h5abc_decision.out`）。
  - 通过项：改动范围满足任务边界，业务代码差异仅在 `src/core/per_file_lock_tuning.hpp`、`src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`、`src/shim/shim.cpp`。
  - 通过项：默认兼容与覆盖生效均成立（默认轮 `source=default`，覆盖轮 `source=env`，Worker/Recover/Shim 与 Recover Commit 参数一致命中）。
  - 通过项：`recover commit` 语义边界保持，仅 `ETIMEDOUT` 触发重试。
  - 通过项：封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`RELEASE_DECISION=SEALED_BLOCKED`），流程状态有效。
- 全局风险与技术债登记：
  - 环境耦合风险持续：沙箱执行面仍可能出现 `shm_open failed: Permission denied`，后续 H5/H6 验收继续固定提权执行面。
  - 参数治理剩余风险：`TACHYON_RECOVER_COMMIT_RETRY_MAX` 缺少上限收敛策略，错误配置可能放大恢复时延；后续并入 H5.d/H5.e 的参数治理清单统一处理。
- 调度动作：
  - `PLAN.md` 已更新：`H5.a`、`H5.b`、`H5.c` 标记为 `[x]`，当前入口推进至 `H5.d/H5.e`。
  - `TASK.md` 下一派工切换为 `H5.d + H5.e`：完成 Worker 上传重试参数与并发/连接参数的环境变量覆盖、启动打印与默认兼容验证。
- 架构知识沉淀：
  - 本轮反馈以功能验收与参数治理推进为主，未出现新的协议级/架构级设计稿，`DESIGN.md` 本轮不追加。

## 76. 本轮 Supervisor 验收记录（2026-03-06 18:40 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 18:30:49 CST）与 Validator 报告（2026-03-06 18:37:57 CST），最终结论为 `通过`。
- H5.d/H5.e 验收判定：
  - 通过项：证据文件齐全（`/tmp/h5de_git_status_pre.out`、`/tmp/h5de_diff_pre.out`、`/tmp/h5de_env_contract.out`、`/tmp/h5de_build.out`、`/tmp/h5de_default_run.out`、`/tmp/h5de_override_run.out`、`/tmp/h5de_marker_scan.out`、`/tmp/h5de_decision.out`）。
  - 通过项：改动边界满足任务约束，业务代码改动集中于 `src/worker/s3_worker.cpp`，未发现越界业务文件。
  - 通过项：默认兼容成立（6 项参数默认值分别为 `3/200/10/16/200/64`）且覆盖生效成立（注入后生效值 `4/150/6/12/80/40`）。
  - 通过项：`recover commit` 语义边界保持，仅 `ETIMEDOUT` 触发重试。
  - 通过项：封板字段一致且有效（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`COMMIT_HASH=N/A`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=src/worker/s3_worker.cpp`、`RELEASE_DECISION=SEALED_BLOCKED`）。
- 全局风险与技术债登记：
  - 运行态可观测性仍有盲区：本轮回归未观测到 `[Upload][FSYNC]` runtime 命中（源码兼容 marker 保留且 `[Stats]` 命中），建议在后续 H5.f/H5.g 增补专用 runtime 探针以闭环。
  - 环境耦合风险持续：沙箱执行面仍可能出现 `shm_open failed: Permission denied`，后续 H5/H6 验收继续固定提权执行面。
- 调度动作：
  - `PLAN.md` 已更新：`H5.d`、`H5.e` 标记为 `[x]`，关键路径推进至 `H5.f`。
  - `TASK.md` 下一派工切换为 `H5.f`：登记并预留缓存/淘汰策略参数的环境变量化入口（默认不启用），并完成边界留证与封板字段回填。
- 架构知识沉淀：
  - 已将 Worker 参数环境变量化契约（键集合、默认值、非法回退与来源打印规则）提炼追加到 `DESIGN.md`，作为 H5.f/H5.g 统一复用约束。

## 77. 本轮 Supervisor 验收记录（2026-03-06 19:03 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 18:54:56 +0800）与 Validator 报告（2026-03-06 19:01:14 +0800），最终结论为 `驳回`。
- H5.f 验收判定：
  - 通过项：证据文件齐全（`/tmp/h5f_git_status_pre.out`、`/tmp/h5f_diff_pre.out`、`/tmp/h5f_build.out`、`/tmp/h5f_default_run.out`、`/tmp/h5f_reserved_run.out`、`/tmp/h5f_marker_scan.out`、`/tmp/h5f_decision.out`）。
  - 通过项：改动边界满足约束，业务代码改动仅 `src/worker/s3_worker.cpp`，`TASK.md` 仅追加反馈。
  - 通过项：8 个 cache/eviction 预留 key 已建立解析与 `group=cache_policy_reserved` 视图；默认不启用行为变更成立。
  - 不通过项：`RELEASE_DECISION=SEALED_BLOCKED` 但缺少“阻塞原因 + 下一最小动作”可执行描述（`H5F_MIN_ACTION=N/A`），不满足封板闸门可回流要求。
- 全局风险与技术债登记：
  - 流程封板风险：未提交状态下若封板描述不完整，会导致下一轮无法可靠承接，形成“技术通过但流程驳回”的重复失败。
  - 总线可读性风险：`TASK.md` 中出现一次异常膨胀中间报告（环境变量整段注入），后续要求仅保留最小必要证据摘要。
- 调度动作：
  - `PLAN.md` 已更新：`H5.f` 调整为 `[!]`，新增 `H5.f.1`（`[ ]`）作为唯一下一入口；`H5.g` 保持待执行。
  - `TASK.md` 下一派工切换为 `H5.f.1`：仅补齐封板最小信息（阻塞原因、hunk 归属、下一最小动作）并触发 Validator 快速复核，禁止新增业务代码改动。
- 架构知识沉淀：
  - 本轮反馈以流程封板修复为主，未产生新的架构/协议设计结论，`DESIGN.md` 不追加。

## 78. 本轮 Supervisor 验收记录（2026-03-06 19:12 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 19:09:01 CST）与 Validator 报告（2026-03-06 19:12:57 CST），最终结论为 `通过`。
- H5.f.1 验收判定：
  - 通过项：封板修复证据齐全（`/tmp/h5f1_git_status_pre.out`、`/tmp/h5f1_diff_s3_worker_pre.out`、`/tmp/h5f1_decision.out`、`/tmp/h5f1_git_status_post.out`、`/tmp/h5f1_diff_s3_worker_post.out`、`/tmp/h5f1_selfcheck.out`）。
  - 通过项：本轮无新增业务代码改动（`H5F1_BUSINESS_CODE_CHANGED=0`），且 `src/worker/s3_worker.cpp` pre/post diff 一致。
  - 通过项：`H5F1_BLOCK_REASON`、`H5F1_HUNK_OWNERSHIP`、`H5F1_MIN_ACTION` 三要素补齐，且下一最小动作可执行。
  - 通过项：模板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`COMMIT_HASH=N/A`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=src/worker/s3_worker.cpp`、`RELEASE_DECISION=SEALED_BLOCKED`）。
  - 通过项：Validator 复核命中 `H5F1_VALIDATOR_READY=1` 与 `H5F1_READY_FOR_VALIDATOR=1`。
- 全局风险与技术债登记：
  - 当前仍为封板态（`COMMIT_CREATED=0`）；后续轮次需继续执行同文件增量归因，防止 `src/worker/s3_worker.cpp` 多主题差异混叠。
  - 环境耦合风险持续：正式回归与审计证据仍需固定提权执行面（`/dev/shm` 可访问）。
- 调度动作：
  - `PLAN.md` 已更新：`H5.f`、`H5.f.1` 标记为 `[x]`，`H5` 主线执行入口切换为 `H5.g`。
  - `TASK.md` 下一派工切换为 `H5.g`：固化“不做环境变量化”的常量清单，并补齐代码注释与证据化回填。
- 架构知识沉淀：
  - 本轮反馈以流程收口与封板一致性为主，未新增架构/协议设计结论，`DESIGN.md` 不追加。

## 79. 本轮 Supervisor 验收记录（2026-03-06 19:56 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 19:51:20 CST）与 Validator 报告（2026-03-06 19:53:37 CST），最终结论为 `通过（SEALED_BLOCKED）`。
- H5.g 验收判定：
  - 通过项：证据文件齐全（`/tmp/h5g_git_status_pre.out`、`/tmp/h5g_diff_worker_pre.out`、`/tmp/h5g_diff_recover_pre.out`、`/tmp/h5g_diff_shim_pre.out`、`/tmp/h5g_non_env_constants.out`、`/tmp/h5g_git_status_post.out`、`/tmp/h5g_diff_worker_post.out`、`/tmp/h5g_diff_recover_post.out`、`/tmp/h5g_diff_shim_post.out`、`/tmp/h5g_constant_refs.out`、`/tmp/h5g_selfcheck.out`）。
  - 通过项：四类常量“禁止运行时覆盖”注释已落地，且 `H5G_TASK_SCOPE_OK=1`、`H5G_NO_NEW_ENV_OVERRIDE=1`、`H5G_READY_FOR_VALIDATOR=1`。
  - 通过项：提交与封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=src/worker/s3_worker.cpp,src/tools/tachyon_recover.cpp,src/shim/shim.cpp`、`RELEASE_DECISION=SEALED_BLOCKED`）。
- 全局风险与技术债登记：
  - 提交流程风险：当前仍有 3 个业务代码文件处于未提交封板态；按“提交与封板闸门”不得直接跨轮推进到 `H6` 功能任务。
  - 审计边界风险：`src/worker/s3_worker.cpp` 现存多主题叠加差异，若直接推进新任务会放大后续 hunk 归因难度。
- 调度动作：
  - `PLAN.md` 已更新：`H5.g` 标记为 `[x]`，新增 `H5.g.1`（`[ ]`）作为唯一下一入口，`H6` 顺延。
  - `TASK.md` 下一派工切换为 `H5.g.1`：执行“提交优先”的封板收口任务，目标是将当前 `CARRYOVER_FILES` 收敛到可审计的 `COMMITTED` 或有效 `SEALED_BLOCKED` 结论。
- 架构知识沉淀：
  - 本轮反馈以验收与流程收口为主，未新增大段架构/数据结构/协议规范，`DESIGN.md` 不追加。

## 80. 本轮 Supervisor 验收记录（2026-03-06 20:16 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 20:04:16 CST）与 Validator 报告（2026-03-06 20:09:12 CST），最终结论为 `通过（COMMITTED）`。
- H5.g.1 验收判定：
  - 通过项：证据文件齐全（`/tmp/h5g1_git_status_pre.out`、`/tmp/h5g1_diff_worker_pre.out`、`/tmp/h5g1_diff_recover_pre.out`、`/tmp/h5g1_diff_shim_pre.out`、`/tmp/h5g1_git_status_post.out`、`/tmp/h5g1_diff_name_post.out`、`/tmp/h5g1_decision.out`、`/tmp/h5g1_git_log_post.out`、`/tmp/h5g1_last_commit_files.out`）。
  - 通过项：提交优先路径达成，已创建原子提交 `f7ad573c43429858cdd8d4fa95fcf887b5e1d980`，且提交文件边界仅包含 `src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`、`src/shim/shim.cpp`。
  - 通过项：模板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=1`、`COMMIT_HASH=f7ad573c43429858cdd8d4fa95fcf887b5e1d980`、`SEAL_MODE=NONE`、`CARRYOVER_FILES=NONE`、`RELEASE_DECISION=COMMITTED`）。
  - 通过项：`H5G1_TASK_SCOPE_OK=1` 且 `H5G1_READY_FOR_VALIDATOR=1`，无封板替代路径残留。
- 全局风险与技术债登记：
  - `H6`（24~48 小时稳定性窗口审计）尚未执行完成，`G1/G2/G3` 仍维持冻结，不进入拆分实现阶段。
  - 验收仍依赖提权执行面访问 `/dev/shm`；沙箱面可能出现 `shm_open failed: Permission denied` 假阴性。
- 调度动作：
  - `PLAN.md` 已更新：`H5.g.1` 与 `H5` 标记为 `[x]`，并将 `H6` 细化为 `H6.a -> H6.b`；执行入口切换到 `H6.a`。
  - `TASK.md` 已覆写下发 `H6.a`：先完成稳定性窗口审计前置校验、审计脚本留档与短窗试运行，再输出进入 `H6.b` 与解除 `G1/G2/G3` 的证据化建议。
- 架构知识沉淀：
  - 本轮反馈以提交收口与流程推进为主，未新增大段架构/协议设计结论，`DESIGN.md` 不追加。

## 81. 本轮 Supervisor 调度记录（2026-03-06 20:32 CST）
- 触发背景：人工新增闸门要求“进入 H6 前先完成测试代码充分且全面的 review”，以避免将测试缺陷误判为稳定性退化。
- 上轮验收读取：
  - `TASK.md` 当前仍为 `H6.a` 派工正文，反馈区暂无新的 Worker/Validator 追加结果。
- 调度动作：
  - `PLAN.md` 已新增 `H5.h`（进入 H6 前测试代码全面 review）并将其设为当前执行入口。
  - `PLAN.md` 已将 `H6` 标记为阻塞态，明确依赖 `H5.h` 先通过后再进入 `H6.a -> H6.b`。
  - `TASK.md` 已覆写下发 `H5.h`：要求对测试脚本做覆盖面/断言有效性/并发窗口/假阳性假阴性风险的证据化审查，并输出可执行修复清单。
- 全局风险与技术债登记：
  - 若跳过 `H5.h` 直接做 `H6`，会放大“测试框架噪声”对稳定性结论的污染风险，导致 G1/G2/G3 解锁依据不可靠。
  - `H6` 与 `G1` 均保持冻结，直至 `H5.h` 提供可审计审查结论。
- 架构知识沉淀：
  - 本轮为调度顺序与质量闸门强化，不涉及新增架构/协议设计结论，`DESIGN.md` 不追加。

## 82. 本轮 Supervisor 调度记录（2026-03-06 20:50 CST）
- 触发背景：人工确认“希望尝试形式化规格 + 模型检查”，要求在不破坏现有 `H5.h` 闸门的前提下启动试点。
- 上轮验收读取：
  - `TASK.md` 当前为 `H5.h` 派工正文，反馈区暂无新的 Worker/Validator 追加结果。
- 调度动作：
  - `PLAN.md` 已新增 `H5.i`（形式化规格 + 模型检查试点），并声明“并行任务，不替代 `H5.h`”。
  - `PLAN.md`/`PROJECT_STATUS.md` 已同步将当前执行入口切换到 `H5.i`，同时保留 `H5.h` 作为进入 `H6` 的硬闸门。
  - `TASK.md` 已覆写下发 `H5.i`：要求产出最小形式化规格、模型检查结果与反例/风险映射，形成可审计决策。
- 全局风险与技术债登记：
  - 若试点规格与实现语义偏离，可能引入“模型通过但实现不满足”的假安全感；需在验收中强制映射到现有脚本 marker 与错误语义。
  - `H5.i` 不单独触发 `G1` 解锁，`G1/G2/G3` 仍严格依赖 `H5.h + H6` 结论。
- 架构知识沉淀：
  - 本轮以试点调度为主，待 `H5.i` 产出稳定规格后再决定是否追加到 `DESIGN.md`。

## 83. 本轮 Supervisor 调度记录（2026-03-06 20:57 CST）
- 上轮验收读取：
  - `TASK.md` 反馈区仍无新的 Worker/Validator 追加结果，本轮无新增可验收实现产出。
- 调度动作：
  - 已修订 `TASK.md`（`H5.i`）约束：补齐状态空间/转移覆盖硬门槛、trace 对齐硬门槛与 `H5I_DECISION_CONSISTENT` 可复算规则，消除主观判定空间。
  - 已同步 `PLAN.md` 的 `H5` 主节点语义为“`H5.h` 完成后再恢复 `[x]`”，避免与并行试点 `H5.i` 产生状态歧义。
- 全局风险与技术债登记：
  - `H5.i` 仍为并行证据增强项，不触发 `H6` 放行，也不触发 `G1/G2/G3` 解锁；主闸门仍为 `H5.h -> H6`。
- 架构知识沉淀：
  - 本轮为调度与验收口径收敛，不涉及新增架构/协议设计结论，`DESIGN.md` 不追加。

## 84. 本轮 Supervisor 验收记录（2026-03-06 21:14 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 18:33:00 +0800）与 Validator 报告（2026-03-06 21:11:47 +0800），最终结论为 `通过（COMMITTED）`。
- H5.i 验收判定：
  - 通过项：证据文件齐全（`/tmp/h5i_git_status_pre.out`、`/tmp/h5i_diff_name_pre.out`、`/tmp/h5i_model_check.out`、`/tmp/h5i_traceability.out`、`/tmp/h5i_decision.out`、`/tmp/h5i_git_status_post.out`、`/tmp/h5i_diff_name_post.out`、`/tmp/h5i_git_log_post.out`、`/tmp/h5i_last_commit_files.out`）。
  - 通过项：模型检查结果满足阈值（`H5I_MODEL_CHECK_PASS=1`、`H5I_STATE_SPACE_SIZE=2716`、`H5I_INVARIANTS_CHECKED=4`、`H5I_TRANSITIONS_DEFINED=16`、`H5I_TRANSITIONS_COVERED=16`、`H5I_COUNTEREXAMPLE_COUNT=0`）。
  - 通过项：追溯与决策一致性满足（`H5I_TRACE_COMPLETE=1`、`H5I_TRACE_INV_ALIGNED=1`、`H5I_TRACE_MEANINGFUL=1`、`H5I_DECISION_CONSISTENT=1`、`H5I_READY_FOR_VALIDATOR=1`）。
  - 通过项：提交边界与字段一致（`COMMIT_CREATED=1`、`COMMIT_HASH=c77df15f5d87329268787c6bb889ffe023cfdb41`、`SEAL_MODE=NONE`、`RELEASE_DECISION=COMMITTED`，提交仅含 `docs/formal/H5I_SPEC.md`、`tests/formal/h5i_model_check.py`、`tests/formal/README.md`）。
- 全局风险与技术债登记：
  - 规格完备性边界：当前模型检查为有界探索（`max_depth=9`），可作为 PoC 证据，但不等价于无限状态空间完备证明；后续若扩大适用范围需扩展深度与故障注入维度。
  - 门禁依赖不变：`H5.i` 完成不替代 `H5.h`；`H6` 与 `G1/G2/G3` 仍依赖 `H5.h -> H6.a -> H6.b`。
- 调度动作：
  - `PLAN.md` 已更新：`H5.i` 由 `[ ]` 标记为 `[x]`；下一执行入口切换为 `H5.h`。
  - `TASK.md` 已覆写下发 `H5.h`：执行测试代码全面 review（覆盖面、断言有效性、并发窗口、假阳性/假阴性），并产出可执行修复清单。
- 架构知识沉淀：
  - 已将 `H5.i` 的形式化状态机边界与可复算决策约束提炼追加到 `DESIGN.md`，作为后续 H6/G1 的协议级审计输入。

## 85. 本轮 Supervisor 验收记录（2026-03-06 21:48 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（`COMMIT_HASH=75914a1be9c8368a76afc2787b57809312fc0b76`）与 Validator 报告（2026-03-06 21:45:45 +0800），最终结论为 `通过（COMMITTED）`。
- H5.h 验收判定：
  - 通过项：证据文件齐全且可读（`/tmp/h5h_git_status_pre.out`、`/tmp/h5h_diff_name_pre.out`、`/tmp/h5h_test_inventory.out`、`/tmp/h5h_assertion_matrix.out`、`/tmp/h5h_syntax_check.out`、`/tmp/h5h_decision.out`、`/tmp/h5h_git_status_post.out`、`/tmp/h5h_diff_name_post.out`、`/tmp/h5h_git_log_post.out`、`/tmp/h5h_last_commit_files.out`）。
  - 通过项：审查报告 `docs/review/H5H_TEST_REVIEW.md` 已落地并包含覆盖地图、分级发现、可执行修复清单与 H6 放行建议。
  - 通过项：决策字段一致且可复算（`H5H_REVIEW_COMPLETE=1`、`H5H_READY_FOR_VALIDATOR=1`、`H5H_DECISION_CONSISTENT=1`），语法校验 5/5 通过（全部 `__SYNTAX_RC_*=0`）。
  - 通过项：提交边界可审计（`COMMIT_CREATED=1`、`SEAL_MODE=NONE`），`git show --name-only --oneline 75914a1` 仅包含 `docs/review/H5H_TEST_REVIEW.md`。
- 全局风险与技术债登记：
  - 新增质量阻塞：`H5.h` 识别 `P0=2`（恢复后缺少内容一致性断言、背压释放断言弱绑定）与 `P1=3+`，当前结论 `H5H_RECOMMENDATION=BLOCK_H6`。
  - 若未先修复上述 P0 即进入 `H6`，稳定性窗口将存在“伪通过”风险，导致 G1/G2/G3 解锁依据失真。
- 调度动作：
  - `PLAN.md` 已更新：`H5.h` 标记 `[x]`；新增 `H5.j/H5.k/H5.l` 修复分支并将 `H5`、`H6/H6.a` 维持阻塞，阻塞条件从“未 review”切换为“P0/P1 修复未完成”。
  - `TASK.md` 已覆写下发 `H5.j`：优先修复 `test_recovery_auto.sh` 恢复后内容一致性断言缺失问题，并按提交/封板字段回填。
- 架构知识沉淀：
  - 已将 `H5.h` 产出的“测试放行契约（恢复后内容一致性 + 请求上下文绑定断言）”提炼追加到 `DESIGN.md`，作为 `H6` 前置质量闸门。

## 86. 本轮 Supervisor 验收记录（2026-03-06 22:13 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（`COMMIT_HASH=475e298fca59556aaf09a8058945dece208e6eab`）与 Validator 报告（2026-03-06 22:08:49 +0800），最终结论为 `通过（COMMITTED）`。
- H5.j 验收判定：
  - 通过项：证据文件齐全且可读（`/tmp/h5j_git_status_pre.out`、`/tmp/h5j_diff_name_pre.out`、`/tmp/h5j_syntax_check.out`、`/tmp/h5j_recovery_auto.out`、`/tmp/h5j_marker_scan.out`、`/tmp/h5j_decision.out`、`/tmp/h5j_git_status_post.out`、`/tmp/h5j_diff_name_post.out`、`/tmp/h5j_git_log_post.out`、`/tmp/h5j_last_commit_files.out`）。
  - 通过项：`tests/scripts/test_recovery_auto.sh` 已补齐恢复后内容一致性断言，覆盖长度一致性 + `SHA-256` 内容一致性，并输出可机审通过/失败 marker。
  - 通过项：语法与最小回归通过（`__H5J_SYNTAX_RC=0`、`__H5J_RUN_RC=0`），且 Validator 提权复核命中 `__CONTENT_ASSERT_OK=1` 与 `[Recovery-Auto] PASS`。
  - 通过项：提交边界与字段一致（`COMMIT_CREATED=1`、`SEAL_MODE=NONE`、`COMMIT_HASH=475e298fca59556aaf09a8058945dece208e6eab`）；`git show --name-only` 仅包含 `tests/scripts/test_recovery_auto.sh`。
- 全局风险与技术债登记：
  - 环境耦合风险持续：沙箱执行面仍可能出现 `shm_open failed: Permission denied`，正式验收继续以可访问 `/dev/shm` 的提权证据为准。
  - `H5.h` 报告中的 P0 尚未清零：`H5.k`（背压 release/timeout 与请求上下文绑定）仍未完成，`H6` 继续阻塞。
- 调度动作：
  - `PLAN.md` 已更新：`H5.j` 标记为 `[x]`，当前执行入口切换为 `H5.k`，`H5/H6` 阻塞条件同步收敛为“待完成 `H5.k/H5.l`”。
  - `TASK.md` 已覆写下发 `H5.k`：修复 `tests/scripts/test_backpressure_guard.sh` 的上下文弱绑定断言，要求 `RUN_ID + WRITE_TARGET + request_tag` 三元组强绑定并留证。
- 架构知识沉淀：
  - 本轮反馈聚焦测试脚本断言补强与验收证据闭环，不包含新增架构协议草案，`DESIGN.md` 不追加。

## 87. 本轮 Supervisor 调度记录（2026-03-06 22:23 CST）
- 触发背景：人工确认“`H6` 不必前置评估 `unit/internal integration/benchmarks`，改为后置到 `H6` 之后执行”。
- 上轮验收读取：
  - `TASK.md` 当前仍为 `H5.k` 派工正文，反馈区暂无新的 Worker/Validator 追加结果。
- 调度动作：
  - `PLAN.md` 已更新：明确 `H6` 门禁聚焦稳定性窗口（`H6.a/H6.b`），并显式标注“不以前置要求 `unit/internal integration/benchmarks` 全量评估”。
  - `PLAN.md` 已新增 `H6.c`：在 `H6.b` 后执行 `unit/internal integration` 代码与用例评估；同时扩展 `J3` 为“benchmark 报告 + benchmarks 脚本/代码评估”。
  - 当前执行入口保持为 `H5.k`，`TASK.md` 维持 `H5.k` 不变（无需切换派工目标）。
- 全局风险与技术债登记：
  - 后置策略可降低 `H6` 前置门禁复杂度，但会把 `unit/internal integration` 评估风险延后；`H6.c` 必须在 `H6.b` 后立即执行，避免带风险进入 `G1` 拆分窗口。
  - benchmark 代码评估与性能报告耦合，需在 `J3` 中同时完成“测试结果 + 误差源审计”，防止仅有吞吐数字缺乏可解释性。
- 架构知识沉淀：
  - 本轮为调度策略与门禁顺序调整，不涉及新增架构协议设计结论，`DESIGN.md` 不追加。

## 88. 本轮 Supervisor 验收记录（2026-03-06 22:44 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 22:35:52 CST，以修正段为准）与 Validator 报告（2026-03-06 22:41:37 CST，以修正段为准），最终结论为 `通过（COMMITTED）`。
- H5.k 验收判定：
  - 通过项：必交证据文件齐全且可读（`/tmp/h5k_git_status_pre.out`、`/tmp/h5k_diff_name_pre.out`、`/tmp/h5k_syntax_check.out`、`/tmp/h5k_backpressure_guard.out`、`/tmp/h5k_marker_scan.out`、`/tmp/h5k_decision.out`、`/tmp/h5k_git_status_post.out`、`/tmp/h5k_diff_name_post.out`、`/tmp/h5k_git_log_post.out`、`/tmp/h5k_last_commit_files.out`）。
  - 通过项：`tests/scripts/test_backpressure_guard.sh` 已落地 `RUN_ID + WRITE_TARGET + request_tag` 三元组强绑定断言，`release/timeout` 判定仅基于三元组命中的请求上下文行。
  - 通过项：语法与最小回归均通过（`__H5K_SYNTAX_RC=0`、`__H5K_RUN_RC=0`），且复核命中 `event=timeout`、`__BP_CONTEXT_ASSERT_PASS=1` 与 `__BP_CMD_RC=0`。
  - 通过项：`/tmp/h5k_decision.out` 6 键齐全且一致（`__H5K_DECISION_CONSISTENT=1`）。
  - 通过项：提交边界与字段一致（`COMMIT_CREATED=1`、`COMMIT_HASH=d0ee25f46ac15c5ea14155f34e864d1b044cbedc`、`SEAL_MODE=NONE`），提交仅包含 `tests/scripts/test_backpressure_guard.sh`。
- 全局风险与技术债登记：
  - 环境耦合风险持续：沙箱执行面仍可能出现 `/dev/shm` 权限限制导致假阴性，正式验收继续以可访问 `/dev/shm` 的执行面证据为准。
  - `H5.h` 清单中的 P1 仍未清零：需通过 `H5.l` 收紧 `test_read_miss_rollback_stress.sh` 的逐轮 marker 机审，降低假阳性/假阴性风险。
- 调度动作：
  - `PLAN.md` 已更新：`H5.k` 标记为 `[x]`，当前执行入口切换为 `H5.l`，`H6/H6.a` 阻塞依赖同步收敛为“依赖 `H5.l` 完成并通过验收”。
  - `TASK.md` 已覆写下发 `H5.l`：优先修复 `test_read_miss_rollback_stress.sh` 逐轮 marker 校验，要求输出可机审证据与提交/封板字段。
- 架构知识沉淀：
  - 已将 `H5.k` 的“背压 release/timeout 必须绑定请求三元组上下文”契约追加到 `DESIGN.md`，作为 `H6` 前置质量闸门的固定规则。

## 89. 本轮 Supervisor 验收记录（2026-03-06 23:27 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 23:16:16 +0800）与 Validator 报告（2026-03-06 23:25:59 +0800），最终结论为 `通过（COMMITTED）`。
- H5.l 验收判定：
  - 通过项：必交证据文件齐全且可读（`/tmp/h5l_git_status_pre.out`、`/tmp/h5l_diff_name_pre.out`、`/tmp/h5l_syntax_check.out`、`/tmp/h5l_stress.out`、`/tmp/h5l_marker_scan.out`、`/tmp/h5l_decision.out`、`/tmp/h5l_git_status_post.out`、`/tmp/h5l_diff_name_post.out`、`/tmp/h5l_git_log_post.out`、`/tmp/h5l_last_commit_files.out`）。
  - 通过项：`tests/scripts/test_read_miss_rollback_stress.sh` 已落地逐轮 marker 强校验，且 `rc=0` 时仅在同轮 `__FIRST_READ_FAILED=1`、`__GREP_OK=1`、`__CMP_OK=1`、PASS marker 同时命中才计入通过。
  - 通过项：语法与最小回归通过（`__H5L_SYNTAX_RC=0`、`__H5L_RUN_RC=0`），聚合结果 `__STRESS_PASS=10`、`__STRESS_FAIL=0`、`__STRESS_SKIP=0`，逐轮 `__STRESS_ROUND_<N>_MARKER_OK=1`。
  - 通过项：提交字段一致（`COMMIT_CREATED=1`、`COMMIT_HASH=ea8343b6f450b120c9cb1388b681bfccb95192c7`、`SEAL_MODE=NONE`、`CARRYOVER_FILES=NONE`），提交边界仅 `tests/scripts/test_read_miss_rollback_stress.sh`。
- 全局风险与技术债登记：
  - 环境耦合风险持续：非提权执行面仍可能命中 `shm_open failed: Permission denied`；`H6` 审计继续以可访问 `/dev/shm` 的执行面证据为准。
  - 兼容性债务登记：`round_*.log` 当前 PASS 文案仍有 legacy 变体（`READ_MISS rollback validation: PASS`）；脚本已兼容双文案，后续可在单轮脚本文案统一后移除 legacy fallback。
- 调度动作：
  - `PLAN.md` 已更新：`H5.l` 标记为 `[x]`，`H5` 主节点恢复 `[x]`，`H6/H6.a` 解除阻塞并切换到执行态 `[ ]`。
  - `TASK.md` 已覆写下发 `H6.a`：执行稳定性窗口预检与短窗审计，回填进入 `H6.b` 的前置判定与解锁建议。
- 架构知识沉淀：
  - 已将 `H5.l` 的“stress PASS 必须同轮 marker 闭环成立”契约追加到 `DESIGN.md`，作为 `H6` 阶段测试可信度硬约束。

## 90. 本轮 Supervisor 验收记录（2026-03-06 23:50 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-06 23:42:18 +0800）与 Validator 报告（2026-03-06 23:48:45 +0800），最终结论为 `通过（COMMITTED）`。
- H6.a 验收判定：
  - 通过项：证据文件齐全且可读（`/tmp/h6a_git_status_pre.out`、`/tmp/h6a_diff_name_pre.out`、`/tmp/h6a_env_check.out`、`/tmp/h6a_shm_probe.out`、`/tmp/h6a_build.out`、`/tmp/h6a_read_miss_single.out`、`/tmp/h6a_read_miss_stress.out`、`/tmp/h6a_recovery_auto.out`、`/tmp/h6a_backpressure_guard.out`、`/tmp/h6a_crc32_guard.out`、`/tmp/h6a_marker_scan.out`、`/tmp/h6a_decision.out`、`/tmp/h6a_git_status_post.out`、`/tmp/h6a_diff_name_post.out`、`/tmp/h6a_git_log_post.out`、`/tmp/h6a_last_commit_files.out`）。
  - 通过项：`docs/review/H6A_SHORT_WINDOW.md` 已创建并包含“执行面说明 / 命令清单 / 关键指标摘要 / 结论 / 风险与说明”五段。
  - 通过项：`/tmp/h6a_decision.out` 满足 6 键唯一性且一致（`H6A_PRECHECK_OK=1`、`H6A_BUILD_OK=1`、`H6A_MIN_REGRESSION_OK=1`、`H6A_METRIC_EVIDENCE_OK=1`、`H6A_READY_FOR_H6B=1`、`H6A_RECOMMENDATION=PROCEED_H6B`）。
  - 通过项：任务边界满足，提交 `a4202cb000d01b57a0c2f0f1964c007fb0da8da7` 仅包含 `docs/review/H6A_SHORT_WINDOW.md`，未触及 `src/**`、`tests/scripts/**`。
  - 通过项：提交与封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=1`、`COMMIT_HASH=a4202cb000d01b57a0c2f0f1964c007fb0da8da7`、`SEAL_MODE=NONE`、`CARRYOVER_FILES=NONE`、`RELEASE_DECISION=COMMITTED`）。
- 全局风险与技术债登记：
  - 执行面耦合风险持续：沙箱内 `/dev/shm` 不可写会触发 `BLOCKED_ENV` 路径；`H6.b` 必须在前置检查中固定可写 `/dev/shm` 执行面。
  - 指标解读风险：`/tmp/h6a_marker_scan.out` 的 `FAIL_count/timeout_count` 为关键字统计，不等价于用例失败；后续长窗审计需统一“返回码 + PASS marker +关键 counter”三重判定口径。
- 调度动作：
  - `PLAN.md` 已更新：`H6.a` 标记为 `[x]`，执行入口切换为 `H6.b`。
  - `TASK.md` 已覆写下发 `H6.b`：执行连续 24~48 小时稳定性审计并输出 `G1/G2/G3` 解锁建议。
- 架构知识沉淀：
  - 本轮反馈为稳定性审计验收与流程推进，不包含新增大段架构/协议规范，`DESIGN.md` 本轮不追加。

## 91. 本轮 Supervisor 调度记录（2026-03-06 23:54 CST）
- 触发背景：人工明确要求将 `H6.b` 稳定性窗口从 `24~48 小时` 调整为 `10 小时`。
- 上轮验收读取：
  - `TASK.md` 反馈区暂无新的 Worker/Validator 追加结果，本轮无新增实现验收。
- 调度动作：
  - `PLAN.md` 已更新：`H6` 建议窗口改为 `10 小时`，`H6.b` 执行描述同步改为“连续 10 小时审计”。
  - `TASK.md` 已覆写口径：`H6.b` 任务背景与执行步骤中的窗口时长统一为 `10 小时`。
  - `PROJECT_STATUS.md` 已同步风险与下一阶段口径，明确当前执行入口为 `H6.b`（10 小时长窗审计）。
- 全局风险与技术债登记：
  - 时间窗缩短会降低对低频抖动的暴露概率；`H6.b` 必须继续保留多指标联合判定（返回码 + PASS marker + timeout/retry 统计）以控制误放行风险。
  - `G1/G2/G3` 解锁前提不变，仍需基于 `H6.b` 的可审计证据作出决策。
- 架构知识沉淀：
  - 本轮为调度参数调整，不涉及新增架构/协议设计结论，`DESIGN.md` 不追加。

## 92. 本轮 Supervisor 验收记录（2026-03-07 11:58 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-07 00:02:38 +0800）与 Validator 报告（2026-03-07 11:48:42 +0800、11:55:13 +0800），最终结论为 `驳回`。
- H6.b 验收判定：
  - 通过项：证据文件齐全且可读，`/tmp/h6b_decision.out` 6 键唯一且字段一致，任务边界满足（未修改 `src/**`、`tests/scripts/**`），封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=docs/review/H6B_LONG_WINDOW.md`）。
  - 不通过项：核心目标“连续 10 小时长窗审计”未达成；`/tmp/h6b_metrics_summary.out` 显示 `H6B_WINDOW_DURATION_SEC=77`，低于 `H6B_WINDOW_TARGET_SEC=36000`，因此不能形成 `G1/G2/G3` 解锁依据。
- 派工前硬检查（按封板闸门执行）：
  - `git status --short` 显示当前业务代码无脏改；脏状态集中在文档/任务域（`M DESIGN.md`、`M TASK.md`、`?? docs/review/H6B_LONG_WINDOW.md` 等）。
  - `git diff --name-only` 显示差异为 `DESIGN.md`、`TASK.md`（检查时点），未发现未封板业务代码改动。
- 全局风险与技术债登记：
  - 稳定性结论风险：当前仅短窗证据，不能外推低频抖动与长尾超时行为，继续冻结 `G1/G2/G3`。
  - 执行面一致性风险：尽管提权复核已确认 `/dev/shm` 可写，但正式结论仍需基于“单次连续 10 小时同执行面”证据，避免多次短窗拼接误判。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b` 标记为 `[!]`，新增 `H6.b.1`（`[ ]`）作为唯一下一入口（补齐 10 小时窗口，非盲重试）。
  - `TASK.md` 下一派工将切换为 `H6.b.1`：在不改业务代码前提下补齐连续 10 小时审计并更新决策文件。
- 架构知识沉淀：
  - 本轮反馈以稳定性证据补齐为主，未新增协议级/数据结构级设计内容，`DESIGN.md` 不追加。

## 93. 本轮 Supervisor 调度记录（2026-03-07 12:27 CST）
- 触发背景：人工要求将当前派工改为“先值守 1 小时版本”，并明确“共享内存相关任务必须提权执行”；同时指出仅修改验收阈值不足以纠正执行行为偏差。
- 上轮验收读取：
  - 维持上一轮结论不变：`H6.b` 失败根因为仅完成 `77s` 单轮短窗，未形成连续窗口证据。
- 调度动作：
  - `PLAN.md` 已更新：
    - `H6.b` 保持 `[!]`，阻塞原因改为“先完成 `H6.b.1` 的提权执行面 1 小时值守预演”。
    - `H6.b.1` 调整为 `[ ]`：单次连续 `3600s` 值守 + 提权执行硬约束。
    - 新增 `H6.b.2`（`[ ]`）：`H6.b.1` 通过后再补齐单次连续 `10h`（`36000s`）并形成最终 `G1/G2/G3` 解锁建议。
  - `TASK.md` 已覆写为 `H6.b.1` 一小时值守版：
    - 从“仅结果约束”升级为“执行框架 + 结果约束”双约束。
    - 新增循环值守骨架（`while` 到时长门槛）与轮次强制留证（`round_summary` + `window_run` markers）。
    - 新增提权执行面硬门槛：共享内存相关命令非提权证据无效，并要求留档 `H6B1_EXEC_PLANE=ESCALATED`。
- 全局风险与技术债登记：
  - 若只改验收阈值而不改执行框架，Worker 仍可能“跑完单轮即结束”，重复产出短窗证据。
  - 一小时值守仅用于验证值守能力与执行面稳定，不直接解锁 `G1/G2/G3`；最终解锁仍取决于 `H6.b.2` 的 10 小时连续窗口。
- 架构知识沉淀：
  - 本轮为调度与执行契约收敛，不涉及新增架构/协议设计，`DESIGN.md` 不追加。

## 94. 本轮 Supervisor 调度记录（2026-03-07 12:27 CST）
- 触发背景：人工明确指出“分段/重复脚本执行会重置运行态，不能代表长时间稳定性”；要求设计真正正确的长时间测试。
- 上轮结论修正：
  - 取消“1 小时内循环执行五个测试脚本”的思路；该模式主要验证脚本可执行性，不满足运行态连续性目标。
- 调度动作：
  - `PLAN.md` 已收敛 `H6.b.1` 语义为：`单 Worker + 单 SHM + 单次连续 1 小时 soak`（提权执行面硬约束保持）。
  - `TASK.md` 已覆写为长稳设计版：
    - 删除“五脚本循环/重复 smoke”作为主负载。
    - 强制一次 Worker 启动与单 SHM 连续窗口，不允许窗口内重启 Worker 或多段拼接。
    - 主负载改为持续写读回环 + 周期 `recover stats` 采样，聚焦运行态连续性。
    - 新增机审字段 `H6B1_WORKER_START_COUNT` 与 `H6B1_WORKER_RESTART_DETECTED`，用于判定是否出现运行态重置。
- 全局风险与技术债登记：
  - 1 小时 soak 仅验证“长稳执行方法正确 + 基础连续性”；不直接作为 `G1/G2/G3` 解锁依据。
  - 最终解锁仍依赖 `H6.b.2` 的单次连续 10 小时窗口。
- 架构知识沉淀：
  - 本轮为测试方法学修正，不涉及新增业务架构协议，`DESIGN.md` 不追加。

## 95. 本轮 Supervisor 调度记录（2026-03-07 12:27 CST）
- 触发背景：人工明确要求“本轮不做预演/方法学验证；除时长外应与 H6 完全一致”。
- 调度口径修正：
  - 将 `H6.b.1` 从“预演验证”调整为“受时长约束的 H6 等价审计”。
  - 明确“唯一区别是窗口时长=1小时（3600s）”；命令矩阵、指标口径、决策键、结论产物均与 `H6.b` 保持一致。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1` 描述改为 H6 等价 1 小时审计；`H6.b.2` 保留为 10 小时补齐复核。
  - `TASK.md` 已覆写：
    - 删除“预演/方法学验证”措辞；
    - 恢复 `H6.b` 一致命令矩阵与决策键（`H6B_*` 六键）；
    - 保持共享内存相关命令“必须提权执行，非提权证据无效”的硬约束。
- 全局风险与技术债登记：
  - 1 小时窗口可作为受限时段下的 H6 等价观测样本，但对低频长尾风险覆盖仍弱于 10 小时窗口；`H6.b.2` 仍用于最终稳定性复核。
- 架构知识沉淀：
  - 本轮为调度口径回归，不新增架构协议内容，`DESIGN.md` 不追加。

## 96. 本轮 Supervisor 调度记录（2026-03-07 13:41 CST）
- 触发背景：针对 `H6.b.1` 语义反复，人工要求将“目标层/流程层/机审层”收敛为单一真相源，避免继续靠自然语言解释。
- 闭环落地动作：
  - `TASK.md` 已新增结构化契约块 `[CENTAUR_TASK_CONTRACT]`，固定 `CONTRACT_ID=H6B1_EQUIV_1H_V1`。
  - 契约固定：
    - 唯一允许差异为 `WINDOW_TARGET_SEC=3600`；
    - `FINAL_UNLOCK_ALLOWED=0`；
    - `H6.b.1` 仅允许 `H6B_RECOMMENDATION=PROCEED_H6B2|KEEP_BLOCKED|BLOCKED_ENV`；
    - 状态机转移显式化（`SHM probe fail -> BLOCKED_ENV`、不达标 -> `KEEP_BLOCKED`、全部达标 -> `PROCEED_H6B2`），且 `H6B_READY_FOR_G123=0`；
    - `UNLOCK_G1` 仅允许在 `H6.b.2` 形成。
  - `PLAN.md` 已改为引用式口径：`H6.b.1` 语义以 `TASK.md` 契约 ID 为准，不再在看板重复重述细节语义。
- 一致性修复：
  - 已修正 `TASK.md` 内部冲突：`PROCEED_H6B2` 不再要求 `H6B_READY_FOR_G123=1`，避免与“本轮不允许最终解锁”冲突。
  - 验收标准新增“契约一致性”硬条款，优先按契约机审。
- 风险与后续：
  - 若后续需调整 `H6.b.1` 判定语义，必须升级 `CONTRACT_ID`，并在 `PLAN/PROJECT_STATUS` 仅引用新 ID，禁止并行保留旧语义文本。

## 97. 本轮 Supervisor 验收记录（2026-03-07 14:15 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-07 13:57:10 +0800，后续 14:04:02 勘误）与 Validator 报告（2026-03-07 14:11:58 +0800），最终结论为 `驳回（SEALED_BLOCKED）`。
- `H6.b.1` 验收判定：
  - 通过项：证据文件齐全且可读；契约 ID 与决策键一致；提权轨迹覆盖达标；强度门槛达标（`H6B_TOTAL_ROUNDS=5`、`H6B_STATS_SAMPLE_COUNT=6`）；任务边界满足（未修改 `src/**`、`tests/scripts/**`）；封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=docs/review/H6B_LONG_WINDOW.md`）。
  - 不通过项：核心目标未达成（`H6B_WINDOW_DURATION_SEC=384 < H6B_WINDOW_TARGET_SEC=3600`）；执行停止条件偏离“按时长门控停止”（固定轮次后结束）；`H6B_LOCK_WAIT_SAMPLE_COUNT=0` 导致 `H6B_MIN_REGRESSION_OK=0`，无法形成正向稳定性结论。
- 全局风险与技术债登记：
  - 执行框架风险：若继续按“固定轮次结束”执行，`H6.b.1` 会重复产出短窗证据，无法满足契约时长门槛。
  - 指标口径风险：`wait_ms` 样本链路未打通会持续使回归判定位为失败，需先在诊断任务中完成采样链路修复与可审计留证。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1` 标记为 `[!]`，新增分支 `H6.b.1.a`（诊断修复）与 `H6.b.1.b`（修复后重跑 1h 等价审计）；`H6.b.2` 依赖入口同步切换到 `H6.b.1.b`。
  - `TASK.md` 下一派工切换为 `H6.b.1.a`，先完成“时长门控 + 采样链路”诊断修复，避免盲目重跑。
- 架构知识沉淀：
  - 本轮反馈聚焦执行门控与观测链路问题，不包含新增架构协议/数据结构设计，`DESIGN.md` 不追加。

## 98. 本轮 Supervisor 验收记录（2026-03-07 15:43 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-07T07:17:30Z）与 Validator 报告（2026-03-07T07:37:49Z），最终结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.1.a` 验收判定：
  - 通过项：14 个必交证据文件齐全且可读；时长门控成立（`H6B1A_WINDOW_DURATION_SEC=936 >= 900`、`H6B1A_STOP_REASON=duration_target_reached`）；停止规则可审计（`STOP_BASIS=duration_gate`）；任务边界满足（未修改 `src/**`、`tests/scripts/**`）；封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=docs/review/H6B_LONG_WINDOW.md,TASK.md`）。
  - 阻塞结论：`H6B1A_WAIT_SAMPLE_PIPELINE_OK=0`、`H6B1A_READY_FOR_H6B1B=0`、`H6B1A_RECOMMENDATION=KEEP_BLOCKED`；当前 `tachyon_recover stats` 样本中未出现 `wait_ms=<number>`，仅见 `timeout_ms/lease_ms/[Stats][Backpressure]` 字段。
- 全局风险与技术债登记：
  - 指标口径风险：若不先统一“锁等待样本键 + 提取规则”，后续 `H6.b.1.b` 1 小时重跑将高概率重复 `LOCK_WAIT_SAMPLE_COUNT=0` 的阻塞结论。
  - 执行面约束风险：共享内存路径仍对执行面敏感；`/dev/shm` 相关命令需继续固定提权执行并保留命令轨迹审计。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.a` 标记为 `[x]`；新增 `H6.b.1.a.1`（`[ ]`，wait 指标口径收敛）；`H6.b.1.b` 调整为 `[!]`（依赖 `H6B1A1_READY_FOR_H6B1B=1`）。
  - `TASK.md` 下一派工切换为 `H6.b.1.a.1`：先完成 wait 样本键收敛与提取规则定版，再决定是否放行 1 小时等价审计。
- 架构知识沉淀：
  - 本轮反馈以指标口径收敛与流程门禁为主，未新增大段架构/协议设计结论，`DESIGN.md` 不追加。

## 99. 本轮 Supervisor 调度纠偏（2026-03-07 15:57 CST）
- 触发背景：人工追问“为何没有 `wait` 指标”，确认当前阻塞并非“未设置参数”，而是“采样源误配”：执行链路将 `tachyon_recover stats` 输出误当作 `wait` 样本来源。
- 纠偏结论：
  - `wait_ms` 属于 `obs_v1` 观测字段，不属于 `stats` 主体输出；`timeout_ms/lease_ms` 为运行配置打印，不能替代锁等待实测值。
  - `H6.b.1.a.1` 的关键工作应是“先固定样本语义，再做提取规则”，而不是继续扩大扫描范围。
- 调度动作：
  - `PLAN.md` 保持不变（任务节点仍为 `H6.b.1.a.1`）。
  - `TASK.md` 已细化三项硬约束：
    - 新增观测开关校验留证（`/tmp/h6b1a1_obs_switch.out`）；
    - 明确 `wait` 样本仅认 `obs_v1.*wait_ms`，`stats` 输出不得充当 `wait` 样本；
    - 新增 `source_contract` 证据与“非 `OBS_V1_WAIT_MS` 必须排他性论证”的验收条款。
- 风险与后续：
  - 若后续仍无法产出 `obs_v1.wait_ms`，必须在 `H6.b.1.a.1` 给出唯一阻塞子因（字段缺失/开关未生效/证据源错误三选一）并停止盲重跑 `H6.b.1.b`。

## 100. 本轮 Supervisor 备忘（2026-03-07 16:00 CST）
- 人工关注点登记：`250ms`（shim lock timeout）当前仅是 fail-fast 阈值，不是“基准延迟”或分位实测结论。
- 当前结论：
  - 在 `obs_v1.wait_ms` 分位证据未齐全前，不对“250ms 是否过高”做结论性判断，也不下发参数调优任务。
  - 待 `H6.b.1.a.1` 完成并产出可审计 `lock_wait_ms(p50/p95/p99/p99.9)` 后，再组织专门讨论“是否需要下调/分组件差异化阈值”。
- 触发条件（进入讨论）：
  - `H6B1A1_WAIT_SAMPLE_PIPELINE_OK=1`
  - 至少一个连续窗口可回算 `lock_wait_ms` 分位，并与 `DESIGN.md` 既定 SLO 阈值对照。

## 101. 本轮 Supervisor 验收记录（2026-03-07 16:37 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-07 16:04:52 +0800，后续 16:05:24 更正）与 Validator 报告（2026-03-07 16:23:44 +0800），最终结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.1.a.1` 验收判定：
  - 通过项：11 个必交证据文件齐全且可读，`/tmp/h6b1a1_decision.out` 为 6 键且各 1 次，任务边界满足（未修改 `src/**`、`tests/scripts/**`），封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=docs/review/H6B_LONG_WINDOW.md,TASK.md`）。
  - 通过项：`docs/review/H6B_LONG_WINDOW.md` 已追加 `H6.b.1.a.1` 小节，候选键扫描、最终采样口径与提取规则、放行建议三部分齐全，且与决策文件一致。
  - 阻塞结论：`H6B1A1_SOURCE_KEY=OBS_V1_WAIT_MS`、`H6B1A1_EXTRACTION_RULE_OK=1`，但 `H6B1A1_SOURCE_EVIDENCE_OK=0`、`H6B1A1_WAIT_SAMPLE_PIPELINE_OK=0`、`H6B1A1_READY_FOR_H6B1B=0`、`H6B1A1_RECOMMENDATION=BLOCKED_ENV`。
- 全局风险与技术债登记：
  - 环境开关风险：观测开关仍为 `__OBS_ENABLE=<UNSET>`，导致 `obs_v1.*wait_ms` 未出现，当前 `H6.b.1.b` 仍无放行依据。
  - 重跑失效风险：若不先做最小环境解阻，直接进入 `H6.b.1.b` 高概率重复 `LOCK_WAIT` 样本为 0 的阻塞结论。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.a.1` 标记为 `[x]`；新增 `H6.b.1.a.2`（`[ ]`，临时导出 `TACHYON_LOCK_OBS_ENABLE=1` 并重跑最小采样窗口）；`H6.b.1.b` 维持 `[!]`（依赖 `H6B1A2_READY_FOR_H6B1B=1`）。
  - `TASK.md` 下一派工切换为 `H6.b.1.a.2`：先消解 `BLOCKED_ENV` 并验证 `obs_v1.*wait_ms` 样本链路，再决定是否放行 1 小时等价审计。
- 架构知识沉淀：
  - 本轮反馈以环境解阻与观测链路收口为主，不包含新增架构协议/数据结构设计，`DESIGN.md` 不追加。

## 102. 本轮 Supervisor 调度微调（2026-03-07 16:54 CST）
- 触发背景：人工明确反馈“当前推进过慢”，要求提升 Worker 自主性。
- 调度策略调整（人类闸门生效）：
  - 保持 `PLAN.md` 任务树不变（当前仍为 `H6.b.1.a.2`），不改变目标与边界；
  - 将 `TASK.md` 从“命令驱动”改为“目标驱动 + 边界约束 + 证据硬约束”；
  - 启用 `Autonomy-L1`：允许 Worker 在本轮内自主选择 A/B/C 执行路径、进行多次最小尝试并自行收敛分支，不再等待二次派工。
- 不变项（防止越界）：
  - 业务代码边界不变：仍禁止修改 `src/**`、`tests/scripts/**`；
  - 决策口径不变：`wait` 样本仅认 `obs_v1.*wait_ms`；
  - 验收格式不变：`/tmp/h6b1a2_decision.out` 六键唯一 + 提交/封板字段一致性。
- 预期收益：
  - 将“单轮诊断 + 二轮补充”压缩为“同轮自主收敛”，减少 Supervisor 往返调度开销；
  - 在不降低审计强度的前提下，提高 `H6.b.1.a.2 -> H6.b.1.b` 的推进速度。
- 架构知识沉淀：
  - 本轮为执行策略调整，不涉及新增业务架构协议；`DESIGN.md` 不追加。

## 103. 本轮 Supervisor 验收记录（2026-03-07 17:14 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-07T09:05:26Z）与 Validator 报告（2026-03-07T09:11:44Z），最终结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.1.a.2` 验收判定：
  - 通过项：12 个必交证据文件齐全且可读；`/tmp/h6b1a2_decision.out` 为 6 键且各 1 次，键名与枚举值匹配。
  - 通过项：放行联动条件满足（`H6B1A2_OBS_SWITCH_EFFECTIVE=1`、`H6B1A2_WAIT_SOURCE_EVIDENCE_OK=1`、`H6B1A2_WAIT_SAMPLE_PIPELINE_OK=1`、`H6B1A2_TOTAL_WAIT_SAMPLES=34`）。
  - 通过项：任务边界满足（未修改 `src/**`、`tests/scripts/**`）；`docs/review/H6B_LONG_WINDOW.md` 已追加 `H6.b.1.a.2` 小节且与结论一致。
  - 通过项：封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=docs/review/H6B_LONG_WINDOW.md,TASK.md`、`RELEASE_DECISION=SEALED_BLOCKED`）。
- 全局风险与技术债登记：
  - 执行面依赖风险：沙箱执行面仍会触发 `shm_open failed: Permission denied`；`H6.b.1.b` 必须继续固定提权执行并保留命令轨迹审计。
  - 流程风险：若跳过本轮封板收口直接推进后续功能，审计边界会混叠；本轮已按“先验收再原子提交”处理。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.a.2` 标记为 `[x]`；`H6.b.1.b` 调整为 `[ ]`（当前入口）；`H6.b.1` 从阻塞态切换到待执行态。
  - `TASK.md` 下一派工切换为 `H6.b.1.b`：按 `CONTRACT_ID=H6B1_EQUIV_1H_V1` 执行单次连续 1 小时等价审计，输出 `H6B_RECOMMENDATION=PROCEED_H6B2|KEEP_BLOCKED|BLOCKED_ENV`。
- 架构知识沉淀：
  - 本轮反馈为执行面放行与流程收口，不包含新增架构协议/数据结构设计，`DESIGN.md` 不追加。

## 104. 本轮 Supervisor 人类闸门微调（2026-03-07 17:24 CST）
- 触发背景：人工提出“当前处于工作时段，不应阻塞在 1 小时长窗执行”。
- 调度策略调整：
  - 保持 `H6.b.1` 最终目标不变（仍需完成 `CONTRACT_ID=H6B1_EQUIV_1H_V1` 的 1 小时等价审计）。
  - 新增前置任务 `H6.b.1.b.0`（10 分钟短窗预检）：仅验证提权执行面稳定性、证据链完整性与回填格式一致性，不替代正式 `H6.b.1.b`。
  - `H6.b.1.b` 调整为依赖 `H6B1B0_RECOMMENDATION=READY_FOR_H6B1B` 后执行，避免在工作时段长时间占用执行窗口。
- 风险与约束：
  - `H6.b.1.b.0` 不产生解锁结论，不得映射为 `PROCEED_H6B2` 或 `UNLOCK_G1`。
  - 若短窗预检失败，必须输出唯一阻塞子因与下一最小动作，禁止直接跳转到 1 小时任务盲重跑。
- 架构知识沉淀：
  - 本轮为执行节奏微调，不涉及新增架构协议/数据结构设计，`DESIGN.md` 不追加。

## 105. 本轮 Supervisor 验收记录（2026-03-07 18:10 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-07T17:47:58+0800）与 Validator 报告（2026-03-07T18:01:36+0800，含 18:09:04 补充说明），最终结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.1.b.0` 验收判定：
  - 通过项：13 个必交证据文件齐全且可读；`/tmp/h6b1b0_decision.out` 为 6 键且各 1 次，键名与枚举值匹配。
  - 通过项：时长门槛达成（`WINDOW_DURATION_SEC=624 >= 600`），并完成提权执行面留证。
  - 阻塞结论：`H6B1B0_PIPELINE_OK=0`、`H6B1B0_READY_FOR_H6B1B=0`、`H6B1B0_RECOMMENDATION=KEEP_BLOCKED`，唯一阻塞子因 `PIPELINE_UNSTABLE_UNDER_ESCALATED_WINDOW`。
  - 关键失败信号：`read_miss_stress` 连续 `summary: pass=0 fail=5`、`recovery_auto` `pool usage did not exceed 0 within 20s`、`backpressure_guard/crc32_guard` 出现 `Too many open files`。
  - 任务边界与封板字段一致：未修改 `src/**`、`tests/scripts/**`；`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=docs/review/H6B_LONG_WINDOW.md,TASK.md`、`RELEASE_DECISION=SEALED_BLOCKED`。
- 全局风险与技术债登记：
  - 容量阈值风险：`TACHYON_MAX_FILES=1024` 触顶时会出现“新文件注册失败 -> shim 映射 `EMFILE` -> 用例出现 `Too many open files`”链路，长窗只是更容易触发，不是唯一触发条件。
  - 稳定性推进风险：在未先收敛 `EMFILE` 触发条件与首错栈前，直接进入 `H6.b.1.b` 1 小时等价审计会高概率重复 `KEEP_BLOCKED`。
  - 执行面耦合风险：非提权执行面仍可能出现 `/dev/shm` 权限问题，稳定性结论继续仅认可提权证据。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.0` 标记为 `[x]`；新增 `H6.b.1.b.1`（`[ ]`，受控诊断）；`H6.b.1.b` 维持 `[!]`（依赖 `H6.b.1.b.1` 判定 `READY_FOR_H6B1B`）。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.1`：执行 1 轮受控诊断（逐命令 FD 快照 + `read_miss_stress` 首错误栈 + FileRegistry 容量证据），输出唯一阻塞子因与放行判定。
- 架构知识沉淀：
  - 已将“FileRegistry 容量触顶与 `EMFILE` 映射链路、触发条件与调度约束”提炼追加到 `DESIGN.md`，作为后续 `H6.b.1.b.1` 与 `H6.b.1.b` 的固定审计约束。

## 106. 本轮 Supervisor 调度策略升级（2026-03-07 18:18 CST）
- 触发背景：人类闸门明确要求“加粗任务粒度、提高 Worker 自主性、禁止纯诊断任务、要求同轮消解 BUG”。
- 上轮验收读取：
  - `TASK.md` 尾部未出现新的 Worker/Validator 追加结果（上一轮派工尚未执行），本轮无新增实现验收结论。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.1` 标记为 `[~]`（废弃，纯诊断口径）；新增 `H6.b.1.b.2`（`[ ]`）作为当前入口，要求“同轮修复 + 回归闭环”一体化交付。
  - `TASK.md` 已覆写为 `H6.b.1.b.2`：明确允许 Worker 修改 `src/**` 与必要测试脚本，禁止“只留诊断证据不落地补丁”，并要求同轮输出 `PATCH + MATRIX + DECISION`。
  - Worker 自主性升级：执行步骤采用目标约束而非微命令编排，允许 Worker 在边界内自主选择最小可行修复路径与复验顺序。
- 全局风险与技术债登记：
  - 任务粒度扩大后，单轮改动面会增加；需通过“最小补丁 + 完整回归矩阵 + 封板字段一致性”控制审计风险。
  - 若同轮修复后仍失败，必须输出“已实施补丁仍失败”的唯一阻塞子因与下一最小动作，禁止回退到纯诊断派工模式。
- 架构知识沉淀：
  - 本轮为调度策略升级，不新增业务架构协议；`DESIGN.md` 不追加。

## 107. 本轮 Supervisor 验收记录（2026-03-07 19:43 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（18:31、19:14、19:19）与 Validator 报告（19:33、19:37）；综合判定为“功能回归通过，但流程审计未闭环”。
- `H6.b.1.b.2` 验收判定：
  - 通过项：`EMFILE` 主根因修复已落地；风险探针已从 `PRE_READ_RC=1/ENOENT` 转为 `PRE_READ_RC=0`；回归矩阵与原口径复测均为 `RC=0`，`READY_FOR_H6B1B` 证据存在。
  - 不通过项：封板字段与最终补丁集不一致（缺少 `src/shim/shim.cpp`）；`post` 快照与 `patch_summary` 未覆盖最终代码状态，审计链断裂。
  - 结论：本节点按流程判定 `SEALED_BLOCKED`，不直接放行 `H6.b.1.b`。
- 派工前硬检查（按封板闸门执行）：
  - `git status --short` 显示未提交业务改动包含 `src/shim/shim.cpp`、`src/worker/s3_worker.cpp` 与 `docs/review/H6B_LONG_WINDOW.md`，并伴随调度文档改动。
  - `git diff --name-only` 与上述一致，确认“`PATCH_APPLIED=1` 且 `COMMIT_CREATED=0`”状态下必须先执行封板任务。
- 全局风险与技术债登记：
  - 若在封板映射未补齐前继续推进新功能任务，会违反“提交与封板闸门”，并导致后续 Validator 审计不可复算。
  - 当前剩余风险主要为流程可审计性，不是功能性回退；下一步应优先完成封板对齐再进入 1h 等价审计。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.2` 标记为 `[!]`（功能通过/流程阻塞）；新增 `H6.b.1.b.3`（`[ ]`）作为当前入口；`H6.b.1.b` 依赖切换为 `H6.b.1.b.3=READY_FOR_H6B1B`。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.3`：仅做封板与证据链对齐，不改业务代码。
- 架构知识沉淀：
  - 已将“preload budget 下的懒注册 + `UNKNOWN_SENTINEL` 读路径回填协议”提炼追加到 `DESIGN.md`，固定后续实现/审查口径。

## 108. 本轮 Supervisor 调度记录（2026-03-07 19:57 CST）
- 触发背景：人工新增风险确认“`open/read` 已修复，但 `access/stat` 在 `UNKNOWN_SENTINEL` 下仍返回 `ENOENT`，会导致先 `stat/access` 再读的业务误判文件不存在”。
- 调度动作：
  - `PLAN.md` 已新增 `H6.b.1.b.4`（`[ ]`）并切换为当前入口；`H6.b.1.b` 调整为 `[!]`，依赖 `H6.b.1.b.4` 结论 `READY_FOR_H6B1B`。
  - 任务口径采用“粗粒度 + 高自主权”：不做细碎命令编排，要求 Worker 在边界内自主选择最小可行实现路径并完成同轮补丁+回归闭环。
- 全局风险与技术债登记：
  - 若仅修复 `open/read` 不修复 `access/stat` 语义，系统将持续存在“可读但不可见”的 API 分叉，影响真实业务决策链。
  - 在该缺口未收敛前，直接推进 `H6.b.1.b` 长窗审计可能掩盖功能一致性风险并放大误判成本。
- 架构知识沉淀：
  - 本轮为任务编排与优先级调整，不新增架构协议条款；`DESIGN.md` 暂不追加，待 Worker 方案落地后再沉淀。

## 109. 本轮 Supervisor 经验沉淀落盘（2026-03-07 20:01 CST）
- 触发背景：人工要求将“两个漏检 bug 反映的测试问题与改正方案”落盘到计划与经验文档，而非仅停留在会话结论。
- 调度动作：
  - `PLAN.md` 已新增 `H6.b.1.b.5`（测试体系加固），专门处理“语义一致性断言缺失 + 边界场景覆盖不足”问题。
  - `H6.b.1.b` 阻塞条件已更新为：同时依赖 `H6.b.1.b.4`（功能修复）与 `H6.b.1.b.5`（测试加固）达成 `READY_FOR_H6B1B`。
  - `LESSONS.md` 已创建并写入本轮教训：问题归因、整改动作、DoD 检查清单、调度策略约束。
- 全局风险与技术债登记：
  - 若只修功能而不补测试契约，后续仍可能在其他 API 组合上重复出现“测试全绿但语义分叉”的漏检。
  - 长窗稳定性结论（`H6.b.1.b` / `H6.b.2`）必须建立在“功能语义一致 + 测试契约完善”之上，否则存在误放行风险。

## 110. 本轮 Supervisor 验收记录（2026-03-07 20:40 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（20:25）与 Validator 报告（20:37），综合结论为 `驳回`。
- `H6.b.1.b.4` 验收判定：
  - 通过项：证据文件齐全、`/tmp/h6b1b4_decision.out` 六键唯一且枚举合法、正向可见性回归与核心脚本回归均通过。
  - 不通过项：Validator 负例补测命中“真实缺失 key 仍 `access/stat` 成功但 `read` 失败”的假阳性（`ACCESS_RC=0`、`STAT_BEFORE_RC=0`、`READ_RC=-1`、`PAYLOAD_MATCH=0`）。
  - 代码归因：`find_or_register_readonly_meta` 在未命中时无条件 `create_or_get`，且 `access/stat/open(readonly)` 共用该路径，导致缺失对象被懒注册为 UNKNOWN sentinel。
- 全局风险与技术债登记：
  - 契约扩张风险：当前实现将“仅 preload budget 命中对象的可见性修复”扩大为“任意缺失路径默认可见”，会污染上层 `stat/access -> read` 决策链。
  - 审计风险：若不补负例断言，长窗任务 `H6.b.1.b` 可能在脚本全绿情况下掩盖语义回归。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.4` 标记为 `[!]`；新增 `H6.b.1.b.4.a`（`[ ]`）作为当前入口；`H6.b.1.b` 阻塞依赖切换为 `H6.b.1.b.4.a` + `H6.b.1.b.5`。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.4.a`：要求最小外科补丁收紧“只读懒注册存在性约束”，并补齐缺失 key 负例机审。
- 架构知识沉淀：
  - 已在 `DESIGN.md` 追加“只读懒注册存在性约束契约”，明确 UNKNOWN sentinel 只能在受控存在性前提下创建。

## 111. 本轮 Supervisor 验收记录（2026-03-07 21:19 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（21:01）与 Validator 报告（21:13），综合结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.1.b.4.a` 验收判定：
  - 通过项：必交证据文件齐全且可读，`/tmp/h6b1b4a_decision.out` 六键唯一且枚举合法。
  - 通过项：正反可见性一致性通过（preload 命中对象 `access/stat/open/read` 一致可用；随机缺失 key `access/stat/open/read` 一致失败）。
  - 通过项：回归最小集通过（`test_read_miss_rollback`、`test_recovery_auto`、`test_backpressure_guard`、`test_crc32_guard` 均 `RC=0`）。
  - 通过项：封板字段一致（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`、`RELEASE_DECISION=SEALED_BLOCKED`）。
- 全局风险与技术债登记：
  - 执行面约束仍在：共享内存相关验证继续依赖提权执行面；非提权环境可能出现 `shm_open failed: Permission denied` 假阴性。
  - 质量门禁仍未闭环：`H6.b.1.b.5` 测试体系加固未完成前，不进入 `H6.b.1.b` 1 小时等价审计。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.4` 与 `H6.b.1.b.4.a` 标记为 `[x]`；当前入口切换为 `H6.b.1.b.5`；`H6.b.1.b` 阻塞条件收敛为仅依赖 `H6.b.1.b.5=READY_FOR_H6B1B`。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.5`：聚焦测试体系加固，补齐语义一致性机审断言与边界场景回归。
- 架构知识沉淀：
  - 本轮反馈以修复验收与流程推进为主，未新增大段架构协议/数据结构设计，`DESIGN.md` 不追加。

## 112. 本轮 Supervisor 调度变更（2026-03-07 21:38 CST）
- 触发背景：人类闸门要求“将测试能力提升任务前置，并对所有测试进行统一规划”，避免仅在脚本层局部加固后再补全体系化测试。
- 上轮验收读取：
  - `TASK.md` 尾部未出现新的 Worker/Validator 追加结果；`H6.b.1.b.5` 尚未开始执行，本轮无新增实现验收结论。
- 调度动作：
  - `PLAN.md` 已更新：新增 `H6.b.1.b.5.a`（`[ ]`）作为当前入口，定义为“全测试统一规划前置任务”（覆盖 `unit/internal/integration/scripts/benchmark`）。
  - `PLAN.md` 已调整依赖：`H6.b.1.b.5` 改为 `[!]`，仅在 `H6.b.1.b.5.a=READY_FOR_H6B1B5` 后执行；`H6.b.1.b` 阻塞条件同步收敛为依赖 `H6.b.1.b.5.a + H6.b.1.b.5` 双节点放行。
  - `H6.c` 口径同步为“规划前置、执行后置”：规划产出前置到 `H6.b.1.b.5.a`，执行评估仍在 `H6.b` 后闭环。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.5.a`：先交付统一覆盖矩阵、分层门禁与执行优先级，再进入具体脚本/用例加固实施。
- 全局风险与技术债登记：
  - 若缺少统一测试蓝图直接做局部补丁，后续仍可能出现“脚本局部全绿但 unit/internal/integration/benchmark 覆盖断层”的门禁盲区。
  - 前置规划会增加一轮文档化成本，但可显著降低后续 `H6.b.1.b.5` 与 `H6.b.1.b` 的返工风险与口径漂移。
- 架构知识沉淀：
  - 本轮为测试治理顺序调整与调度口径统一，不涉及新增业务协议/数据结构设计，`DESIGN.md` 暂不追加。

## 113. 本轮 Supervisor 调度变更（2026-03-07 21:50 CST）
- 触发背景：人类闸门要求“给 Worker 更多自主性，同时详细描述目标，并提高约束边界和验收标准”。
- 上轮验收读取：
  - `TASK.md` 尾部未出现新的 Worker/Validator 追加结果；`H6.b.1.b.5.a` 尚无可验收执行产出。
- 调度动作：
  - `PLAN.md` 保持当前入口 `H6.b.1.b.5.a` 不变（不跳过前置规划节点），并将执行口径标注为“高自主 + mode 矩阵 + 样本阈值 + stress 强制项 + 计数键”。
  - `TASK.md` 将覆写为强化合同版本：放开 Worker 的执行路径选择权，但收紧可修改文件边界、证据清单、机审键值与放行条件。
  - `H6.b.1.b.5` 与 `H6.b.1.b` 阻塞关系保持不变，避免在蓝图未量化前提前进入实现与长窗审计。
- 全局风险与技术债登记：
  - 若仅“放权”而不量化，仍会出现结果不可复算、评审口径漂移的问题。
  - 若仅“加约束”而不给自主权，执行效率会下降并放大 Supervisor 的编排负担。
  - 本轮采用“目标强约束 + 执行弱编排”的折中策略，降低返工与伪通过风险。
- 架构知识沉淀：
  - 本轮仅为测试治理合同升级，不新增业务协议/数据结构定义，`DESIGN.md` 暂不追加。

## 114. 本轮 Supervisor 验收记录（2026-03-07 22:47 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（22:06、22:26）与 Validator 报告（22:44），综合结论为 `需补证（SEALED_BLOCKED）`，本轮不直接放行 `H6.b.1.b.5.a`。
- `H6.b.1.b.5.a` 验收判定：
  - 通过项：11 个必交证据文件齐全；`decision.out` 17 键完整且格式匹配；样本/mode/语义维度/stress/gate 层数阈值均达标；双矩阵 CSV 表头与 schema 校验通过；边界改动受控（未触碰 `src/**`、`tests/**`）。
  - 不通过项：Validator 明确三类风险未闭环：`benchmark smoke` 独立复现实跑未形成可复算产物；`TASK.md` append-only 缺少 pre/post 快照级取证；`docs/review/H6B_LONG_WINDOW.md` 与最新 `inventory/decision` 量化口径存在漂移。
  - 流程判定：在补证闭环前，`H6.b.1.b.5.a` 维持阻塞态，不进入 `H6.b.1.b.5` 实施。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.5.a` 标记为 `[!]`；新增 `H6.b.1.b.5.b`（`[ ]`）作为当前入口；`H6.b.1.b.5` 与 `H6.b.1.b` 的依赖切换为 `H6.b.1.b.5.b` 放行后再推进。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.5.b`：封板前补齐“三件套证据”（benchmark smoke 独立复现、append-only pre/post+diff、长窗文档量化一致性）并输出唯一决策。
- 全局风险与技术债登记：
  - 若不补齐独立复现实证，`H6` 后续分层门禁将存在“文档可执行但不可复算”风险。
  - 若不固化 append-only 取证，`TASK.md` 作为唯一总线的可审计性会持续下降。
  - 若不修正长窗量化漂移，后续 `H6.b.1.b.5` 的阈值判断会出现口径分叉。
- 架构知识沉淀：
  - 已将“分层门禁阈值优先级、`RC77 -> BLOCKED_ENV`、repeat 策略与 append-only 证据要求”提炼追加到 `DESIGN.md`，作为后续 `H6.b.1.b.5` 实施与 Validator 审查固定口径。

## 115. 本轮 Supervisor 验收记录（2026-03-07 23:15 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（23:01:34 草稿 + 23:02:00 完整回填）与 Validator 报告（23:11:52），综合结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.1.b.5.b` 验收判定：
  - 通过项：必交证据 12 项齐全且可读；`/tmp/h6b1b5b_decision.out` 严格 13 键且各 1 次；`H6B1B5B_TASK_APPEND_ONLY_OK=1`、`H6B1B5B_TASK_DIFF_HAS_ONLY_APPEND=1`；`H6B1B5B_LONG_WINDOW_ALIGNED=1`。
  - 通过项：benchmark smoke 独立复现成立（`H6B1B5B_BENCH_CMD_RC=0`、`H6B1B5B_BENCH_ARTIFACT_EXISTS=1`、`H6B1B5B_BENCH_METRIC_COLUMNS_OK=1`、`H6B1B5B_BENCH_INDEPENDENT_REPRO_OK=1`）。
  - 放行结论：`H6B1B5B_SCHEMA_OK=1`、`H6B1B5B_BLOCKER_COUNT=0`、`H6B1B5B_READY_FOR_H6B1B5=1`、`H6B1B5B_RECOMMENDATION=READY_FOR_H6B1B5`。
- 全局风险与技术债登记：
  - 执行面耦合风险仍在：非提权执行面可能出现 `shm_open failed: Permission denied`，后续涉及共享内存路径的回归仍需保留 `RC77/BLOCKED_ENV` 分流纪律。
  - 流程噪音风险：本轮 Worker 先追加了 1 条不完整草稿后再补完整报告；虽未阻断验收，但会降低审计清晰度，后续任务继续要求“单次完整回填”。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.5.a` 与 `H6.b.1.b.5.b` 标记为 `[x]`；`H6.b.1.b.5` 切换为 `[ ]` 当前入口；`H6.b.1.b` 维持 `[!]` 并仅依赖 `H6.b.1.b.5=READY_FOR_H6B1B`。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.5`：执行测试体系加固实施，优先落地 `access/stat/open/read` 语义一致性机审断言与边界场景回归。
- 架构知识沉淀：
  - 本轮反馈以证据补齐与流程放行为主，不包含新增架构协议/数据结构定义，`DESIGN.md` 不追加。

## 116. 本轮 Supervisor 验收记录（2026-03-08 14:22 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-08 14:15:26 +0800）；本轮无可采信的 Validator 放行结论，综合判定为 `未通过（SEALED_BLOCKED）`。
- `H6.b.1.b.5` 验收判定：
  - 不通过项：未按本节点合同交付 `h6b1b5` 证据闭环（`/tmp/h6b1b5_*` 决策/机审/schema 与回归矩阵未形成新的可验收结果）。
  - 不通过项：Worker 回填 `CARRYOVER_FILES=TASK.md`，说明本轮实际产出是“长窗失败复盘”而非“测试体系加固实施”，与 `H6.b.1.b.5` 任务边界不一致。
  - 结论：`H6.b.1.b.5` 不得判定成功，转入阻塞态处理。
- 关于“昨晚 10 小时是否成功”的正式结论：
  - 结论为“不成功”。首个硬错误位于 `round 237`，报错 `No space left on device (os error 28)`。
  - 关键证据：`/tmp` tmpfs 容量耗尽（约 `6.3G`，`100%`），其中 `/tmp/tachyon_recovery_auto` 累积约 `6.2G`。
  - 风险归因：属于“环境容量 + 脚本产物生命周期策略”阻塞，不是已确认的业务语义回归；但在阻塞消解前，不能记为通过。
- 关于“当前是并行还是串行”的澄清：
  - 现有 `run_h6b2_10h_window.sh` 在 round 内按 case `for` 循环逐个执行，为串行模型，不是多 case 并行压测。
  - 现有问题不是“并行占满核心”导致失败，而是“循环短测模型 + 产物累积”导致的长窗失真与容量阻塞。
- 调度动作：
  - 派工前硬检查：`git status --short` 与 `git diff --name-only` 已回填；当前脏改集中在调度文档与 `docs/review/H6B_LONG_WINDOW.md`，未出现本轮未授权业务源码新增改动。
  - `PLAN.md` 已更新：`H6.b.1.b.5` 标记为 `[!]`；新增 `H6.b.1.b.5.c`（`[ ]`）作为当前入口（长窗产物治理与模型校准）。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.5.c`：除 `/tmp` 产物治理与 `ENOSPC` 防线外，新增硬约束“将循环短测降级为 preflight，并落地单会话（单 worker + 单 SHM + 不重置）验收模式 smoke 入口”，再回到 `H6.b.1.b.5` 语义断言实施。
- 全局风险与技术债登记：
  - 模型解释风险：当前 `H6.b.2` 脚本属于“循环短测长窗”，与“单实例不重置长稳”模型不同，结论不可混用。
  - 容量复发风险：若不默认回收 `recovery_auto` 大体积中间文件，10h 审计高概率重复 `ENOSPC` 阻塞。
  - 证据失真风险：容量耗尽会污染长窗状态文件与日志完整性，导致“窗口未结束前证据链先损坏”。
- 架构知识沉淀：
  - 已将“长窗模型定义、内容一致性与产物策略解耦、`ENOSPC -> BLOCKED_ENV`”提炼追加到 `DESIGN.md`（第 28 节）。

## 117. 本轮 Supervisor 调度策略更新（2026-03-08 14:30 CST）
- 触发背景：人类反馈“串行跑 10 小时导致迭代周期过长”，要求缩短单轮反馈时间。
- 当前执行模型澄清：
  - 现有 `run_h6b2_10h_window.sh` 在 round 内按 case `for` 循环逐个执行，属于串行 case 执行，不是并行矩阵。
  - `run_h6b2_10h_supervised.sh` 也是一次启动一个 window 进程并等待返回，不是多 lane 并行调度。
- 调度动作：
  - `PLAN.md` 已新增 `H6.b.2.pre`（并行预检矩阵）：建议 `4 lane x 45~90min` 并行短窗，仅用于快速暴露问题与决定是否进入终局 10h。
  - `H6.b.2` 最终解锁口径不变：仍需 `H6.b.2.b` 的单次连续 10h（单 worker + 单 SHM + 不重置）才能形成 `UNLOCK_G1`。
- 预期收益：
  - 日常回归从“每轮等待 10h”改为“先并行短窗快速筛错”，把多数失败在 1~2 小时墙钟内暴露。
  - 仅在预检通过后触发终局 10h，降低无效长窗重跑次数。

## 118. 本轮 Supervisor 文档固化（2026-03-08 14:40 CST）
- 触发背景：人类要求“以后如何避免 `/tmp` 填满问题，且必须写入文件”。
- 落地动作：
  - 已更新 `LESSONS.md`（新增第 3 节）并固化：模型声明、产物默认回收、容量 marker、`ENOSPC -> BLOCKED_ENV`、预检预算检查、并行预检与终局 10h 的职责边界。
  - 该规则作为后续 `H6.b.1.b.5.c / H6.b.2.pre / H6.b.2.b` 的固定审查基线，不再依赖口头约定。
- 风险收敛：
  - 将“发现晚、反馈慢、归因混”三类问题前移到 preflight 与短窗阶段，避免再次在长窗后段才暴露容量阻塞。

## 119. 本轮 Supervisor 调度记录（2026-03-08 16:20 CST）
- 上轮验收读取：`TASK.md` 尾部未出现新的 Worker/Validator 反馈追加，本轮无可判定“通过”的新增执行证据。
- 验收判定：`H6.b.1.b.5.c` 维持未完成；在“长尾延迟是主目标”这一口径下，旧合同缺少明确的阶段职责分账（稳态判定 vs 故障注入）与可机审映射。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.5.c` 标记为 `[!]`（合同口径阻塞）；新增 `H6.b.1.b.5.d`（`[ ]`）作为当前入口，专门把“修正后方案”固化为可执行任务合同。
  - `PLAN.md` 已细化 `H6.b.2`：`H6.b.2.pre` 增加敏感性并行 lanes；`H6.b.2.b` 明确为终局 `36000s` 稳态长尾判定；新增 `H6.b.2.c` 故障注入扩展窗口并明确“不参与 `UNLOCK_G1`”。
- 架构知识沉淀：
  - `DESIGN.md` 已追加第 29 节《H6.b.2 修正后长窗合同（长尾主目标优先）》：固定三层执行模型、10h 分阶段操作、长尾指标采样区间与 `ENOSPC -> BLOCKED_ENV` 硬规则。
- 风险与技术债登记：
  - 本轮执行中再次命中 `/tmp` 容量耗尽导致文档写入失败（`no space left on device`）；已做最小清理恢复写入能力，后续仍需在执行合同中强制容量预算与 marker 先行，避免证据链中途损坏。

## 120. 本轮 Supervisor 复评纠偏（2026-03-08 16:50 CST）
- 触发背景：人类明确指出当前 `TASK` 仍建立在“问题版 10h 短测模型”之上，未先消解 `ENOSPC` 与模型分流落地风险。
- 上轮验收读取：`TASK.md` 尾部无新增 Worker/Validator 反馈，当前无“已修复”证据可采信。
- 静态复评证据：
  - `tests/scripts/run_h6b2_10h_window.sh` 仍是 `while` + `for case` 串行短测拼接模型（非单会话终局模型）。
  - `tests/scripts/run_h6b2_10h_supervised.sh` 仍以 segment 方式反复拉起 window（属于拼接运行，不是单次连续会话）。
  - `tests/scripts/test_recovery_auto.sh` 仅有 `RECOVERY_AUTO_CLEANUP_S3`（默认 `0`），本地 `EXPECTED_SOURCE_FILE/RECOVERED_OBJECT_FILE` 默认回收策略未落地，存在 `/tmp` 累积风险。
- 调度纠偏动作：
  - `PLAN.md` 已更新：`H6.b.1.b.5.d` 标记为 `[~]`（执行顺序不合理）；新增 `H6.b.1.b.5.e`（`[ ]`）作为当前入口，先做工程落地再进入终局合同。
  - `TASK.md` 将切换为 `H6.b.1.b.5.e`：要求先完成“去短测化 + ENOSPC 防线 + smoke 级可机审证据”，禁止直接开跑终局 10h。
- 风险与技术债登记：
  - 在脚本层工程阻塞未消解前直接执行终局合同，会造成“理论口径正确、执行现实失真”的伪推进。
  - 本轮结论：先修执行模型与容量防线，再做 `H6.b.2.pre/b/c` 的终局执行是唯一可靠顺序。

## 121. 本轮 Supervisor 文档修订（2026-03-08 17:20 CST）
- 触发背景：人类要求将“清理对象存储和 `/tmp`”从口头动作升级为任务合同中的强制执行项。
- 文档动作：
  - `TASK.md` 已更新：在 `H6.b.1.b.5.e` 中新增“对象存储 + `/tmp` 清理”前置步骤，并新增清理证据文件与机审键（`H6B1B5E_S3_CLEANUP_OK`、`H6B1B5E_TMP_CLEANUP_OK`）。
  - `PLAN.md` 已同步：`H6.b.1.b.5.e` 描述增加“先清理再修复”顺序约束。
- 目的：
  - 避免历史测试对象和临时产物污染后续长窗结果。
  - 将环境卫生从“人工补救”升级为“流程内可机审门禁”。
- 风险控制：
  - 若对象存储不可达或清理失败，必须分流为 `BLOCKED_ENV`，禁止继续拼接后续测试结论。

## 122. 本轮 Supervisor 基线固化（2026-03-08 17:40 CST）
- 触发背景：人类要求将“下一阶段 1~5 点执行计划”明确保存为可追溯文档基线，并避免重复执行已完成的全量清理。
- 文档动作：
  - `DESIGN.md` 已新增第 30 节《H6.b.2 执行总计划（人类确认版）》，逐条固化 `H6.b.1.b.5.e`、`H6.b.2.pre`、`H6.b.2.b`、`H6.b.2.c`、决策收口五点计划。
  - `PLAN.md` 已同步：
    - `H6.b.1.b.5.e` 调整为“对象存储 + /tmp 先验后清（必要时清理）”。
    - `H6.b.2.b` 判定指标明确为 `p95/p99/波动率/timeout_rate/retry_success_rate`。
    - 新增 `H6.b.2.d` 决策收口节点。
  - `TASK.md` 已同步：清理步骤改为“先验后清”，并新增 `H6B1B5E_CLEANUP_SKIPPED` 机审键，支持“环境已洁净则跳过全量清理”。
- 风险控制：
  - 清理动作从“每轮必做”升级为“阈值触发”，避免重复耗时与不必要扰动。
  - 仍保留硬门禁：对象存储不可达或清理失败必须 `BLOCKED_ENV`，不得继续形成测试结论。

## 123. 本轮 Supervisor 验收记录（2026-03-08 17:49 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（08:45 UTC）与 Validator 报告（09:46 UTC），综合结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.1.b.5.e` 验收判定：
  - 通过项：14 项必交证据文件齐全且可读；`decision.out` 19 键结构与枚举完全匹配（`__SCHEMA_OK=1`）。
  - 通过项：环境卫生前置满足“先验后清”规则（对象桶可达且可跳过清理；`/tmp` 容量与关键目录体积处于阈值内，`CLEANUP_SKIPPED=1` 合规）。
  - 通过项：执行模型分流已落地（`short_matrix_loop` 串行 preflight 标记明确；`single_session_soak` 单 worker/单 SHM/无 case for-loop），两条 smoke 复验均 `RC=0`。
  - 通过项：`test_recovery_auto.sh` 保留内容一致性断言（长度+hash），并实现本地产物默认回收+显式保留开关；连续两轮无目录线性膨胀。
  - 通过项：`ENOSPC -> BLOCKED_ENV` 分类规则已在脚本与机审证据中固化。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.5.e` 与 `H6.b.1.b.5.c` 标记为 `[x]`，`H6.b.1.b.5` 切换为 `[ ]` 当前入口，`H6.b.1.b` 维持 `[!]` 且仅依赖 `H6.b.1.b.5=READY_FOR_H6B1B`。
  - `TASK.md` 下一派工切换为 `H6.b.1.b.5`：落实语义一致性机审断言与边界场景回归（preload budget / 高基数 / 跨会话）。
- 全局风险与技术债登记：
  - 本轮为 `SEALED_BLOCKED`（`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`SEAL_MODE=ANNOTATED_SEAL`）；在进入 `H6.b.1.b` 前仍需完成 `H6.b.1.b.5` 并决定是否原子提交或继续封板。
  - Validator 已提示后续建议：在终局长窗补充可控 `ENOSPC` 注入负向证据，增强环境阻塞分类实证强度。

## 124. 本轮 Supervisor 验收记录（2026-03-08 18:44 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（18:16）与 Validator 报告（18:38），综合结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.1.b.5` 验收判定：
  - 通过项：15 项必交证据文件齐全且可读，`/tmp/h6b1b5_schema_check.out` 机审显示 `decision.out` 为“12 键、各 1 次、无多余键”。
  - 通过项：语义一致性与边界回归全部达标：`H6B1B5_SEMANTIC_ASSERT_INSTALLED=1`、`H6B1B5_EXISTING_PATH_CONSISTENT=1`、`H6B1B5_MISSING_PATH_CONSISTENT=1`、`H6B1B5_PRELOAD_BUDGET_CASE_OK=1`、`H6B1B5_HIGH_CARDINALITY_CASE_OK=1`、`H6B1B5_CROSS_SESSION_CASE_OK=1`。
  - 通过项：兼容与 smoke 条件满足：`H6B1B5_BACKWARD_MARKERS_PRESERVED=1`、`H6B1B5_SMOKE_RC=0`。
  - 放行项：`H6B1B5_BLOCKER_COUNT=0`、`H6B1B5_READY_FOR_H6B1B=1`、`H6B1B5_RECOMMENDATION=READY_FOR_H6B1B`。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1.b.5` 标记为 `[x]`，`H6.b.1.b` 解除阻塞并切换为 `[ ]` 当前入口。
  - `TASK.md` 下一派工切换为 `H6.b.1.b`：执行单次连续 1 小时等价审计（`CONTRACT_ID=H6B1_EQUIV_1H_V1`）并输出 `H6B_RECOMMENDATION`。
- 全局风险与技术债登记：
  - 执行面耦合风险持续存在：共享内存路径在未提权沙箱下会命中 `RC=77`（`/dev/shm` 不可写），后续仍需保留“提权复验 + `BLOCKED_ENV` 分流”纪律。
  - 稳定性总门禁尚未完成：`H6.b.1.b` 与 `H6.b.2` 未完成前，`G1/G2/G3` 继续冻结。
- 架构知识沉淀：
  - 本轮反馈为执行验收与门禁放行，不包含新的协议/数据结构设计，`DESIGN.md` 本轮不追加。

## 125. 本轮 Supervisor 调度记录（2026-03-08 23:39 CST）
- 上轮验收读取：
  - 从 `TASK.md` 尾部读取到 Worker 报告（23:34），确认已完成以下关键动作：`FSYNC ACK` 串行化修复、模型测试 `test_fsync_ack_serialization` 通过、提权短测 `H6B2_RECOMMENDATION=COMPLETED` 且锁超时计数为 0。
  - 本轮按人类闸门执行“跳过 Validator，由人工核验”策略，不再等待 Validator 回合。
- 验收判定与阶段结论：
  - `H6.b.1.b` 按“已执行 1h 等价窗口 + wait_ms 问题已修复 + 人类闸门接受不复跑”判定完成，调度入口前移到 `H6.b.2.0`。
  - 当前不再新增 1h 复跑任务，直接准备 10h 夜间无人值守审计。
- 1 小时测试与 `wait_ms` 问题闭环明细（本轮补充）：
  - 原始 1h 结果（2026-03-08 20:19:41）：
    - `H6B1B_WINDOW_RC=0`
    - `H6B1B_WINDOW_DURATION_SEC=3661`（达到 `>=3600`）
    - `H6B1B_WAIT_SAMPLE_PIPELINE_OK=0`（`H6B1B_WAIT_MS_SAMPLE_COUNT=0`）
    - 决策：`H6B1B_RECOMMENDATION=KEEP_BLOCKED`
  - 根因定位（2026-03-08 20:28:53）：
    - 采样逻辑仅扫 `round_*_recover_stats.out`，而该输出无 `wait_ms` 字段。
    - 同轮 case 日志存在 `wait_ms` 样本（证据计数：recover_stats=0，case_logs=1240）。
  - 采样链路修复（2026-03-08 21:20:16）：
    - `tests/scripts/run_h6b2_10h_window.sh` 的 `collect_wait_samples()` 增加 fallback（`source=fallback_case_logs`）。
    - 提权短测恢复样本：`H6B2_LOCK_WAIT_SAMPLE_COUNT=27`，不再为 0。
  - 并发锁路径补丁与回归（2026-03-08 21:44~23:34）：
    - 修复“持锁等待 ACK”与读锁长持有竞争，新增 `FSYNC ACK` 串行化与 pinned-page 防护。
    - 最新提权短测（`h6b2_fsync_serial_smoke_escalated_20260308_233010_2886282`）关键结果：
      - `H6B2_LOCK_WAIT_SAMPLE_COUNT=111`
      - `H6B2_LOCK_TIMEOUT_OR_FAIL_COUNT=0`
      - `H6B2_FILE_CLOSE_PRECHECK_FAIL_COUNT=0`
      - `H6B2_RECOMMENDATION=COMPLETED`
  - 调度判定依据：
    - 1h 时长达标证据已存在，`wait_ms` 问题已形成“根因 -> 修复 -> 短测复验”闭环；
    - 本轮按人类闸门不再消耗时间复跑 1h，直接推进 10h 夜间审计准备。
- `wait_ms` 真实锁竞争故障闭环（基于 `TASK.md` 21:44~23:34 报告）：
  - 故障显性化（2026-03-08 21:44）：
    - 在已修观测链路后，仍稳定出现 `file_close_precheck wait_ms=500 timeout=1 result=fail`，并触发门禁阻塞。
    - 关键证据：`/tmp/tachyon_h6b2_10h/h6b1b_short_fix4_20260308_214215_2824515/round_1_read_miss_gating_attempt_1.log:90-92`（`retry_idx=0/1/2` 全失败）；同轮 `decision.out` 显示 `H6B2_LOCK_TIMEOUT_OR_FAIL_COUNT=3`、`H6B2_FILE_CLOSE_PRECHECK_FAIL_COUNT=1`、`H6B2_RECOMMENDATION=KEEP_BLOCKED`。
  - 根因定位（2026-03-08 21:55）：
    - 阻塞点为 Worker `FILE_CLOSE precheck` 写锁获取（`acquire_per_file_write_guard_with_obs_retry(...)`）。
    - 本质是同文件并发路径锁竞争（shim 与 worker 交错），非采样脚本误判；同日志后续 FSYNC 可拿锁，说明是竞争窗口而非锁损坏。
  - 一阶修复与口径收敛（2026-03-08 22:26）：
    - 门禁从“总失败”收敛为“未消解失败（unresolved）”，新增 `H6B2_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT` 保留观测。
    - 结果：`H6B2_RECOMMENDATION=COMPLETED`、`H6B2_FILE_CLOSE_PRECHECK_FAIL_COUNT=0`、`H6B2_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=2`，说明仍有瞬时竞争但可在同轮消解。
  - 二阶根因修复（2026-03-08 23:04）：
    - 关键修复：`shim_fread/resolve_readonly_meta_presence` 在 `trigger_read_miss_and_wait` 前释放读锁，消除“持读锁等待导致写锁饥饿”。
    - 副作用与修复：出现 `deallocate on pinned page` 后，在 `FILE_CLOSE` reclaim 前增加 `still_pinned` 检查，存在 pinned 页即跳过回收。
    - 结果：`H6B2_LOCK_TIMEOUT_OR_FAIL_COUNT=0`、`H6B2_FILE_CLOSE_PRECHECK_FAIL_COUNT=0`、`H6B2_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=0`，`file_close_precheck` 全部 `wait_ms=0 timeout=0 result=ok`。
  - 三阶加固（2026-03-08 23:34）：
    - 落地 FSYNC ACK 串行化（单文件单 in-flight），并新增模型回归 `test_fsync_ack_serialization`。
    - 最新提权短测：`H6B2_LOCK_WAIT_SAMPLE_COUNT=111`、`H6B2_LOCK_TIMEOUT_OR_FAIL_COUNT=0`、`H6B2_FILE_CLOSE_PRECHECK_FAIL_COUNT=0`，且 `round_*_read_miss_gating_attempt_1.log` 未再出现 `wait_ms=500 timeout=1`。
  - 当前结论：
    - “`wait_ms` 真实锁竞争故障”在短测与模型测试层面已闭环；是否在长窗（10h）下持续收敛，待 `H6.b.2` 最终验证。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.1/H6.b.1.b` 标记为 `[x]`，新增 `H6.b.2.0` 作为当前入口（统计增强 + benchmark 指标 + 直接启动 10h）。
  - `TASK.md` 将覆写为 `H6.b.2.0` 合同：聚焦“10h 统计与 benchmark 指标补强 + 启动无人值守 10h 单会话运行 + 启动证据留档”。
- 全局风险与技术债登记：
  - 跳过 Validator 会降低独立红队拦截强度；本轮以“机审键完整性 + 证据文件可复算 + 人工复核”替代双层验证。
  - 无人值守 10h 运行存在环境漂移风险（S3 抖动、`/tmp` 容量、`/dev/shm` 可写性）；需在启动前输出 preflight 与 heartbeat 证据，失败按 `BLOCKED_ENV` 分流。

## 126. 本轮 Supervisor 验收记录（2026-03-09 12:00 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（00:04 + 11:59 补充）；本轮按人类闸门“跳过 Validator，由人工核验”执行。
- `H6.b.2.0` 验收判定：
  - 通过项：必交证据文件齐全且可读（`/tmp/h6b20_git_status_pre.out`、`/tmp/h6b20_diff_name_pre.out`、`/tmp/h6b20_preflight.out`、`/tmp/h6b20_10h_nohup.out`、`/tmp/h6b20_launch.out`、`/tmp/h6b20_pid.out`、`/tmp/h6b20_heartbeat.out`、`/tmp/h6b20_machine_assert.out`、`/tmp/h6b20_decision.out`、`/tmp/h6b20_schema_check.out`、`/tmp/h6b20_git_status_post.out`、`/tmp/h6b20_diff_name_post.out`）。
  - 通过项：`/tmp/h6b20_decision.out` 严格 10 键且各 1 次，机审通过（`schema_check_pass=1`）；`H6B20_LAUNCH_RC=0`、`H6B20_RUN_STARTED=1`、`H6B20_RUN_PID=2903942`、`H6B20_HEARTBEAT_OK=1`、`H6B20_ENV_BLOCKED=0`、`H6B20_BLOCKER_COUNT=0`、`H6B20_RECOMMENDATION=RUNNING_10H`。
  - 通过项：单会话 10h 长窗已自然结束（`H6B2_WINDOW_DURATION_SEC=36008`，`H6B2_RECOMMENDATION=COMPLETED`）。
  - 风险项：最终 `decision.out` 显示 `H6B2_LOCK_WAIT_SAMPLE_COUNT=0`、`H6B2_BENCH_SAMPLE_COUNT=0`（分位值为 `NA`），当前结论仅可证明“运行稳定”，不足以证明“长尾指标收敛”。
  - 流程结论：`H6.b.2.0` 记为完成；`H6.b.2` 维持阻塞并转入“观测链路补齐”分支，继续 `SEALED_BLOCKED` 节奏。
- 派工前硬检查（提交与封板闸门）：
  - `git status --short` 与 `git diff --name-only` 已回填；当前业务脏改仍包含 `src/shim/shim.cpp`、`src/worker/s3_worker.cpp`、`tests/scripts/test_recovery_auto.sh` 等历史改动，未做跨主题回退。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.2.0` 标记为 `[x]`；`H6.b.2` 调整为 `[!]`；新增 `H6.b.2.1`（`[ ]`）作为当前入口。
  - `TASK.md` 下一派工切换为 `H6.b.2.1`：在不改 `src/**` 前提下补齐 `single_session_soak` 观测采样链路，并加入“样本非零否则 `KEEP_BLOCKED`”硬门禁。
- 全局风险与技术债登记：
  - 观测链路风险：当前单会话健康日志数据源被吸收（`/dev/null`）会导致“窗口完成但指标全 0”的伪通过。
  - 判定风险：若不引入“样本非零”硬门禁，`H6.b.2` 可能再次产出不可用于 `UNLOCK_G1` 的终态结果。
- 架构知识沉淀：
  - 已将“单会话统计采样源约束 + 非零样本门禁 + 推荐值分流”提炼追加到 `DESIGN.md`，作为后续 `H6.b.2` 审查固定口径。

## 127. 本轮 Supervisor 验收记录（2026-03-09 13:30 CST）
- 从 `TASK.md` 尾部读取到 Worker 多段补丁报告与 Validator 两段审查结论；最终以 Validator 2026-03-09 13:25 CST 的“已补证”结论为准。
- `H6.b.2.1` 验收判定：
  - 通过项：单会话观测链路已补齐，短窗复现得到 `H6B2_LOCK_WAIT_SAMPLE_COUNT=81`、`H6B2_BENCH_SAMPLE_COUNT=9`，样本源分别为 `single_session_worker_log` 与 `stats_and_case_logs`。
  - 通过项：非零样本硬门禁已生效；在最终 canonical 证据回刷后，`/tmp/h6b21_decision.out` 满足 `H6B21_STATS_SOURCE_OK=1`、`H6B21_LOCK_SAMPLE_NONZERO=1`、`H6B21_BENCH_SAMPLE_NONZERO=1`、`H6B21_NONZERO_GATE_ENFORCED=1`、`H6B21_SMOKE_RC=0`、`H6B21_ENV_BLOCKED=0`、`H6B21_BLOCKER_COUNT=0`、`H6B21_READY_FOR_H6B2_PRE=1`、`H6B21_RECOMMENDATION=READY_FOR_H6B2_PRE`。
  - 风险闭环：Validator 首轮驳回的唯一阻塞点是 canonical 证据滞后，而非功能失败；补证后该阻塞已解除。
- 派工前硬检查（提交与封板闸门）：
  - `git status --short` 已回填；当前 `H6.b.2.1` 业务差异已收敛到 `tests/scripts/run_h6b2_10h_window.sh`、`tests/scripts/run_h6b2_10h_supervised.sh` 与 `tests/scripts/refresh_h6b21_canonical_evidence.sh`，适合按单意图原子提交。
  - 工作区仍存在其它历史脏改（如 `src/**`、`tests/CMakeLists.txt` 等），本轮不得混入 `H6.b.2.1` 提交边界。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.2.1` 标记为 `[x]`，`H6.b.2` 当前入口切换为 `H6.b.2.pre`。
  - `TASK.md` 下一派工切换为 `H6.b.2.pre`：先在隔离执行面完成并行短窗预检矩阵，再决定是否进入终局稳态 10h。
- 全局风险与技术债登记：
  - `/dev/shm` / `shm_open` 相关复核在沙箱内会出现 `Permission denied`；后续凡涉及共享内存真实运行的复验，必须继续使用提权真实环境，否则容易误判为 `BLOCKED_ENV`。
  - canonical 证据刷新已成为 `H6.b.2` 收尾刚性步骤；若后续 smoke 结果写入非 canonical 前缀，必须先回刷再申请放行。
- 架构知识沉淀：
  - 已将“单会话 benchmark 补样、lock_wait fallback 采样、canonical 证据原子回刷”追加到 `DESIGN.md`，作为 `H6.b.2` 后续轮次固定契约。

## 128. 本轮 Supervisor 规划修订记录（2026-03-09 13:38 CST）
- `TASK.md` 尾部检查结果：当前无新一轮 Worker/Validator 追加反馈；上一轮 `H6.b.2.1` 的验收结论保持不变，仍以 `READY_FOR_H6B2_PRE` 为当前已知最优结论。
- 草案评估来源：已审阅 `/tmp/h6b2_prep_20260308_192329_2646051` 下 `01~06` 六份草案，结论为“可直接吸收约束 70%，需按现有总线口径裁剪 30%”。
- 直接采纳项：
  - `H6.b.2.pre` 默认 `4 lanes x 3600s`，若时长异构则强制输出 `/tmp/h6b2pre_lane_plan.csv` 作为唯一时长事实源。
  - preflight 新增对象存储可达性与脚本可执行性检查；lane 证据固定为 `window/decision/metrics/status` 四件套。
  - 新增 `/tmp/h6b2pre_decision_keys.allowlist`，便于 Validator 做白名单/漏键/多键快检。
  - `H6.b.2.b` 终局判定强制回填 `THRESHOLD_PROFILE_ID` 与 `THRESHOLD_DIFF_NOTE`，并固定三分流优先级 `BLOCKED_ENV > KEEP_BLOCKED > UNLOCK_G1`。
  - 若 `H6.b.2.pre / H6.b.2.b` 命中 `ENOSPC/RC77` 或 `/dev/shm`/S3/`/tmp` 环境阻塞，后续回流任务应套用“环境解阻最小任务”模板，不得直接扩展为业务代码返工。
- 裁剪/不直接采纳项：
  - 草案中的 `H6.b.2.pre` 18 键 `decision` 与 `READY_FOR_H6B2B` 枚举未直接采用；当前仓库继续维持“`decision` 10 键 + `machine_assert/schema_check/lane_matrix` 承载扩展细节”的口径，以避免再次引入 schema 漂移。
  - 原因：`H6.b.2.a` 仍是 `pre` 与 `b` 之间的独立必经节点，因此 `pre` 任务只能给出 `READY_FOR_H6B2_A`，不能越级写成 `READY_FOR_H6B2B`。
- 调度动作：
  - `PLAN.md` 已细化 `H6.b.2.pre / H6.b.2.b` 文字口径；`TASK.md` 已按采纳后的草案重写，补入 `lane_plan.csv`、per-lane quartet、对象存储 preflight、`decision_keys.allowlist` 与 `BLOCKED_ENV` 分流要求。
  - `PROJECT_STATUS.md` 本轮保留 YELLOW，不改变阶段结论，只提升 `H6.b.2.pre` 的可执行精度与 Validator 可复算性。
- 新增风险登记：
  - `docs/review/H6B_LONG_WINDOW.md` 仍未镜像 `H6.b.2.pre / H6.b.2.b` 新口径；当前视为文档一致性债，不阻塞本轮执行，但应在 `H6.b.2.b` 前补齐。

## 129. 本轮 Supervisor 验收与调度记录（2026-03-09 16:04 CST）
- `TASK.md` 尾部检查结果：用户为提速自行操作 Worker 并跳过独立 Validator；当前可采信的最新主线结果是 `H6.b.2.pre` 的最终证据集已稳定落到 `/tmp/h6b2pre_*`。
- `H6.b.2.pre` 验收判定：
  - 通过项：`/tmp/h6b2pre_decision.out` 严格 10 键且各 1 次，键集与 `/tmp/h6b2pre_decision_keys.allowlist` 完全一致；`/tmp/h6b2pre_schema_check.out` 为 `SCHEMA_PASS=1`。
  - 通过项：`/tmp/h6b2pre_lane_matrix.tsv` 显示 `baseline / lock_sensitivity / backpressure_sensitivity / retry_sensitivity` 共 4 个 lane，均 `rc=0`、`recommendation=COMPLETED`、`lock_sample_count=207`、`bench_sample_count=23`、`timeout_or_fail_count=0`。
  - 通过项：4 个 lane 的 `window/decision/metrics/status` 四件套均存在，且产物前缀未串线。
  - 结论：本轮按人工验收放行 `H6.b.2.pre -> H6.b.2.a`，但明确记录“独立 Validator 缺席”。
- 边界偏移登记：
  - Worker 在当前 TASK 之外又推进了性能/超时修复，并已有提交 `a6de142`、`3b56a70`、`521271d`；该组改动不影响 `H6.b.2.pre` 通过判定，但说明执行面已出现“跨任务并行推进”。
  - 当前按事实回填收益与风险，不将其追溯改写为上一轮 TASK 的正式验收对象。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.2.pre` 标记为 `[x]`，`H6.b.2` 当前入口切换为 `H6.b.2.a`。
  - `TASK.md` 下一派工切换为 `H6.b.2.a`：固化终局长窗必须使用 `single_session_soak` 的执行模型与 guard，并同步修正文档口径。
- 全局风险与技术债登记：
  - 本轮未执行独立 Validator；后续凡涉及 `a6de142` / `3b56a70` 的稳定性结论，需在 `H6.b.2.b` 前至少补一次针对性回归抽查。
  - `docs/review/H6B_LONG_WINDOW.md` 仍落后于当前执行口径，应并入 `H6.b.2.a` 同轮修正。
- 架构知识沉淀：
  - 已将 `retry_sensitivity` 的 runtime-surface 边界以及 `BACKGROUND` 上传必须避开前台写锁竞争的约束追加到 `DESIGN.md`。

## 130. 本轮 Supervisor 任务压缩记录（2026-03-09 16:13 CST）
- 用户要求压缩 `H6.b.2.a`；经复核，当前节点的核心价值是“锁死终局执行模型”，不是继续扩展取证面。
- 调整原则：保留最小必要 guard（`single_session_soak` 作为唯一终局入口、`short_matrix_loop` 被显式拒绝、文档口径同步），删除不影响结论的冗余快照/重复证据要求。
- 阶段结论不变：`H6.b.2.pre` 已通过、`H6.b.2.a` 仍是进入 `H6.b.2.b` 前的必要护栏，但现在收敛为 guard-only 小任务。
- `PLAN.md` 不变；`TASK.md` 已改写为压缩版，仅要求最小脚本补丁、正负各一次 smoke 与 6 键机审结论。

## 131. 本轮 Supervisor 计划重排记录（2026-03-09 16:28 CST）
- 依据 `实验设计与指标清单.md` 复核后确认：当前主要缺口是“实验产品化能力”，不是 `H6.b.2` 主线功能缺失；因此不将 `H6.b.2` 膨胀成完整论文实验平台建设任务。
- 计划调整：
  - `H6.b.2` 保持稳定性门禁主线，但执行顺序改为 `H6.b.2.a -> H6.b.2.c -> H6.b.2.b -> H6.b.2.d`。
  - `H6.b.2.c` 前置为短任务 fail-fast gate，至少覆盖 `kill worker` 或 `netem/后端错误` 之一。
  - `H6.b.2.b` 继续保留为唯一 `UNLOCK_G1` 依据，但改为“按人类可用时间最终调度”的最后长窗任务。
  - `H6.b.2.d` 负责统一封板，不再让长窗结论散落在多轮口头说明中。
- 缩时策略（不降低解锁证据等级）：
  - 允许通过 `H6.b.2.a`、`H6.b.2.c` 和已有 `H6.b.2.pre` 先排掉明显错误，再决定何时开 10h 长窗；这些短任务只能产出 `READY_FOR_H6B2_B/KEEP_BLOCKED/BLOCKED_ENV` 级别信号，不能替代 `UNLOCK_G1`。
  - `H6.b.2.b` 允许在命中明确环境阻塞、内容一致性硬失败、样本硬门禁失败等情形时 fail-fast 早停，以减少无效占用；若未命中早停，则仍需完整 `36000s` 才能形成解锁证据。
- `H6.c` 已重构为实验体系规划轨：吸收 `G2`、`W2/W3/W4`、统一指标面与汇总 pipeline 的建设项，可在 10h 长窗排班前穿插推进，但不替代 `H6.b.2` 的门禁结论。

## 132. 本轮 Supervisor 验收与调度记录（2026-03-09 16:56 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-09 16:46 CST）与 Validator 报告（2026-03-09 16:52 CST），综合结论为 `通过（SEALED_BLOCKED）`。
- `H6.b.2.a` 验收判定：
  - 通过项：`/tmp/h6b2a_guard_summary.out`、`/tmp/h6b2a_single_session_smoke.out`、`/tmp/h6b2a_guard_reject.out`、`/tmp/h6b2a_decision.out`、`/tmp/h6b2a_schema_check.out` 齐全且可读。
  - 通过项：`/tmp/h6b2a_decision.out` 为严格 6 键且各 1 次，`H6B2A_RECOMMENDATION=READY_FOR_H6B2_B`，联动条件 `MODEL_GUARD_OK=1`、`SHORT_LOOP_REJECTED=1`、`DOC_SYNC_OK=1`、`ENV_BLOCKED=0` 全部满足。
  - 通过项：终局执行模型 guard 已锁死；正向 smoke 命中 `__H6B2_EXEC_MODEL=single_session_soak`，负向 smoke 命中 `__H6B2_MODEL_GUARD_REJECT=1` 且 `RC=64`。
  - 通过项：修改边界受控，仅涉及 `tests/scripts/run_h6b2_10h_window.sh`、`tests/scripts/run_h6b2_10h_supervised.sh`、`docs/review/H6B_LONG_WINDOW.md`。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.2.a` 标记为 `[x]`，`H6.b.2` 当前入口切换为 `H6.b.2.c`。
  - `TASK.md` 下一派工切换为 `H6.b.2.c`：以 `kill worker` 作为最小 fault-injection gate，验证 `single_session_soak` 的 fail-fast、错误传播与恢复可控性。
- 全局风险与技术债登记：
  - `single_session_soak` 正向 smoke 在未提权沙箱内仍可能因 `/dev/shm` 权限返回伪失败；后续凡复现该路径，仍需优先确认执行面可写 `/dev/shm`。
  - `H6.b.2.c` 仅是前置故障注入 gate，结论上限仍是 `READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV`，不得升级替代 `H6.b.2.b` 的 `UNLOCK_G1` 判定。
- 架构知识沉淀：
  - 已将 `terminal_long_window -> single_session_soak`、`preflight_precheck -> short_matrix_loop`、以及 supervised 包装器仅限 precheck 的 guard 契约追加到 `DESIGN.md`。


## 133. 本轮 Supervisor 计划调整记录（2026-03-09 17:09 CST）
- `TASK.md` 尾部检查结果：当前仍停留在 Supervisor 刚下发的 `H6.b.2.c` 任务正文，尚无新的 Worker/Validator 追加反馈；因此本轮属于“用户复盘后改派”，不是对 `H6.b.2.c` 的执行验收。
- 调整原因：用户指出昨晚 10h 运行出现“结果未落盘、关键输出被吸收到 `/dev/null`”的问题；结合既有风险登记（单会话健康日志曾被 `/dev/null` 吸收），确认当前缺口不是 `H6.c` 实验平台能力，而是 `H6.b.2` 长窗执行面的观测/守护契约仍未前置固化。
- 计划调整：
  - `H6.c` 继续保留为可穿插推进的实验规划轨，不再表述为“必须等 `H6.b.2` 全部做完后才开始”。
  - 在 `H6.b.2` 主线上新增 `H6.b.2.b.0`，并将当前入口从 `H6.b.2.c` 改为 `H6.b.2.b.0`。
  - `H6.b.2` 的推荐执行顺序调整为 `a -> b.0 -> c -> b -> d`：先补齐长窗日志 sink / heartbeat / watchdog 护栏，再做 fault-injection，再排 10h 终局窗口。
- 新增风险与分流口径：
  - 若运行起始阶段未创建固定 `run_dir`、`stdout/stderr/trace/heartbeat/status` 产物，或 sink 指向 `/dev/null`，应直接归类为“执行面/守护契约失败”，不得等价记为“长窗稳定通过但无指标”。
  - 运行中若 heartbeat 停滞、日志尺寸长期不增长、或 watchdog 判定 stale，应尽快告警并终止该轮，不再依赖人工第二天事后检查。
- 调度动作：
  - `PLAN.md` 已更新：新增 `H6.b.2.b.0`，并把 `H6.b.2` 当前入口切换为该节点。
  - `TASK.md` 下一派工改写为 `H6.b.2.b.0`：落实文件驱动的长窗观测与守护护栏，要求兼容普通 shell watchdog，而不是常驻大模型对话守护。
- 架构知识沉淀：
  - 已将“log sink preflight + heartbeat + 文件驱动 watchdog + 非 `/dev/null` 强约束”追加到 `DESIGN.md`，作为后续 `H6.b.2.c/H6.b.2.b` 的固定执行合同。

## 134. 本轮 Supervisor 验收与调度记录（2026-03-09 17:52 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-09 17:27 / 17:34 CST）与 Validator 报告（2026-03-09 17:45 CST），综合结论为 `通过（READY_FOR_H6B2_C；执行态曾为 SEALED_BLOCKED）`。
- `H6.b.2.b.0` 验收判定：
  - 通过项：`/tmp/h6b20_guard_plan.out`、`/tmp/h6b20_launch_smoke.out`、`/tmp/h6b20_watchdog_ok.out`、`/tmp/h6b20_watchdog_alert.out`、`/tmp/h6b20_decision.out`、`/tmp/h6b20_schema_check.out` 齐全且可读。
  - 通过项：`/tmp/h6b20_decision.out` 严格 7 键且各 1 次，最终为 `H6B20_RECOMMENDATION=READY_FOR_H6B2_C`；联动条件 `SINK_PREFLIGHT_OK=1`、`STARTUP_ARTIFACTS_OK=1`、`HEARTBEAT_OK=1`、`WATCHDOG_OK=1`、`ENV_BLOCKED=0` 全部满足。
  - 通过项：提权正向 smoke 命中 `RUN_RC=0`、`ARTIFACT_READY=1`、`WATCHDOG_STATE_AT_SAMPLE=HEALTHY_RUNNING`；负向 `/dev/null` sink preflight 命中 `RC=65`，证明关键输出被吞没时能够 fail-fast。
  - 通过项：修改边界受控，仅涉及 `tests/scripts/run_h6b2_10h_window.sh`、新增 `tests/scripts/h6b2_watchdog.sh`、`docs/review/H6B_LONG_WINDOW.md`，并已满足封板字段一致性。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.2.b.0` 标记为 `[x]`，`H6.b.2` 当前入口切换为 `H6.b.2.c`。
  - 下一派工恢复为 `H6.b.2.c`：优先以 `kill worker` 作为最小 fault-injection gate，验证 `single_session_soak` 的 fail-fast、错误传播与恢复可控性。
- 全局风险与技术债登记：
  - 未提权沙箱内的 `shm_open failed: Permission denied` 已明确归类为执行面约束；后续凡复用该入口，仍需先确认 `/dev/shm` 可写性，再判断 `BLOCKED_ENV` 或功能阻塞。
  - `H6.b.2.c` 仍是前置故障注入 gate，结论上限只能是 `READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV`，不得替代 `H6.b.2.b` 的 `UNLOCK_G1` 判定。
- 架构知识沉淀：
  - 已将 `H6.b.2.b.0` 验收后的健康态 marker、`/dev/null` sink fail-fast 语义以及环境阻塞/功能阻塞分流口径追加到 `DESIGN.md` 第 40 节。

## 135. 本轮 Supervisor 验收与调度记录（2026-03-09 18:36 CST）
- 从 `TASK.md` 尾部读取到 Worker 报告（2026-03-09 18:21 CST）与 Validator 报告（2026-03-09 18:31 CST），综合结论为 `通过（READY_FOR_H6B2_B；执行态为 SEALED_BLOCKED）`。
- `H6.b.2.c` 验收判定：
  - 通过项：`/tmp/h6b2c_fault_plan.out`、`/tmp/h6b2c_baseline_smoke.out`、`/tmp/h6b2c_kill_worker_smoke.out`、`/tmp/h6b2c_decision.out`、`/tmp/h6b2c_schema_check.out` 齐全且可读。
  - 通过项：`/tmp/h6b2c_decision.out` 严格 7 键且各 1 次，最终为 `H6B2C_RECOMMENDATION=READY_FOR_H6B2_B`；联动条件 `H6B2C_FAULT_INJECTION_OK=1`、`H6B2C_FAIL_FAST_OK=1`、`H6B2C_ERROR_PROPAGATION_OK=1`、`H6B2C_WATCHDOG_ALERT_OK=1`、`H6B2C_ENV_BLOCKED=0` 全部满足。
  - 通过项：提权 baseline smoke 命中 `__BASELINE_RC=0`、`__BASELINE_WATCHDOG_STATE=HEALTHY_IDLE`、`__BASELINE_LAST_EVENT=finalized:KEEP_BLOCKED`；提权 `kill worker` smoke 命中 `__KILL_FAULT_RESULT=KILLED`、`__KILL_WORKER_EXIT_REASON=FAULT_INJECTED_KILL_WORKER`、`__KILL_WATCHDOG_STATE=ALERT_WORKER_EXIT`、`__KILL_WATCHDOG_LAST_ALERT=fault_injected_worker_exit:3402418`。
  - 通过项：修改边界受控，仅涉及 `tests/scripts/run_h6b2_10h_window.sh`、`tests/scripts/h6b2_watchdog.sh`、新增 `tests/scripts/h6b2_fault_injector.sh`、`docs/review/H6B_LONG_WINDOW.md`；Validator 已确认封板字段一致。
- 调度动作：
  - `PLAN.md` 已更新：`H6.b.2.c` 标记为 `[x]`，`H6.b.2` 当前入口切换为 `H6.b.2.b`。
  - `TASK.md` 下一派工切换为 `H6.b.2.b`：执行终局单次连续 `36000s` 稳态窗口，并按阈值画像输出 `UNLOCK_G1|KEEP_BLOCKED|BLOCKED_ENV` 结论。
- 全局风险与技术债登记：
  - `single_session_soak` 路径仍依赖可写 `/dev/shm`；若沙箱内复现 `shm_open failed: Permission denied`，应优先归类为执行面约束，再决定是否提权复跑。
  - `H6.b.2.b` 仍是当前主线唯一可形成 `UNLOCK_G1` 的节点；`H6.b.2.c` 的通过仅说明 fail-fast / 错误传播 / watchdog 告警链路可审，不得替代终局长窗结论。
- 架构知识沉淀：
  - 已将 `kill worker` 注入的 arm 条件、`worker.pid -> fault_injection.status.env -> watchdog ALERT_WORKER_EXIT` 证据链、以及 `BLOCKED_ENV` 分流口径追加到 `DESIGN.md` 第 41 节。


## 136. 本轮 Supervisor 计划调整记录（2026-03-09 19:00 CST）
- `TASK.md` 尾部检查结果：当前仍停留在 Supervisor 刚下发的 `H6.b.2.b` 任务正文，尚无新的 Worker/Validator 追加反馈；因此本轮属于‘依据人类排班约束改派’，不是对 `H6.b.2.b` 的执行验收。
- 排班输入：按人类当前说明，正式无人值守长窗更适合在 `2026-03-10 00:00` 之后启动；`2026-03-09` 当前时段距离该窗口仍约 5 小时。若现在直接启动 `36000s` 长窗，会占用人类在实验室的可操作时间，收益低于先做 review / rehearsal。
- 计划调整：
  - 在 `H6.b.2.b` 前新增 `H6.b.2.b.pre`，用于对照 `实验设计与指标清单.md` 做指标/证据覆盖审计，明确 `H6.b.2.b` 今晚必须具备的指标集合，以及可后置到 `H6.c/J3` 的论文级指标。
  - 在 `H6.b.2.b` 前新增 `H6.b.2.b.smoke`，用于执行一次 5 分钟同路径 rehearsal，只验证发车链路、落盘与 decision 收口，不替代终局 `36000s` 结论。
  - `PLAN.md` 当前入口从 `H6.b.2.b` 切换为 `H6.b.2.b.pre`；执行顺序调整为 `a -> b.0 -> c -> b.pre -> b.smoke -> b -> d`。
- 指标边界（来自 `实验设计与指标清单.md` 的本轮收敛口径）：
  - 今晚 `H6.b.2.b` 必须优先锁定：`P95`、`P99`、`LATENCY_VOLATILITY`、`TIMEOUT_RATE`、`RETRY_SUCCESS_RATE`、`LOCK_WAIT_SAMPLE_COUNT`、`BENCH_SAMPLE_COUNT`、`WATCHDOG_FINAL_STATE`、`STATUS_LAST_EVENT`、`THRESHOLD_PROFILE_ID`、`THRESHOLD_DIFF_NOTE`。
  - 可后置到 `H6.c/J3`：正式 `G2=SHM-only` 对照组、`strace -c`/CPU/context switch 系统层面板、队列长度分布、`READ_MISS/Range GET/UploadPart/U/W` 全量机制层面板、自动出图/环境指纹 pipeline。
- 调度动作：
  - `TASK.md` 下一派工应改写为 `H6.b.2.b.pre`，先完成 review 和 launch checklist 固化，再进入 `H6.b.2.b.smoke`。
  - 在 `H6.b.2.b.pre` / `H6.b.2.b.smoke` 完成前，不建议启动正式 `H6.b.2.b` 长窗。


## 137. 本轮 Supervisor 计划精简记录（2026-03-09 19:15 CST）
- `TASK.md` 尾部检查结果：当前仍停留在 Supervisor 刚下发的 `H6.b.2.b.pre` 任务正文，尚无新的 Worker/Validator 追加反馈；因此本轮属于‘依据人类精简要求做的计划重构’，不是对 `H6.b.2.b.pre` 的执行验收。
- 精简动作：
  - 将 `H6.b.2.b.pre` 与 `H6.b.2.b.smoke` 合并为统一的 `H6.b.2.b.ready`，保持‘先 review，后视情况进入 5 分钟 rehearsal’的两阶段内部顺序，但不再拆成两个独立节点。
  - 将 `H6.b.2.d` 并入 `H6.b.2.b`，使终局 `36000s` 长窗在完成后直接承担最终 decision 收口职责，避免重复写一轮总结节点。
  - 将 `H6.c.2/H6.c.3/H6.c.4` 收缩为统一的 `H6.c.2`，作为‘实验产品化蓝图’规划节点；保留 `H6.c.1` 独立存在，因为 `G2=SHM-only` 定义问题仍是结构性前置条件。
- 调度动作：
  - `PLAN.md` 当前入口从 `H6.b.2.b.pre` 切换为 `H6.b.2.b.ready`；执行顺序收敛为 `a -> b.0 -> c -> b.ready -> b`。
  - `TASK.md` 下一派工应改写为 `H6.b.2.b.ready`，在同一轮里完成指标/证据 review、launch checklist 固化，以及条件满足时的 5 分钟同路径 rehearsal。
- 原则不变：
  - `H6.b.2.b.ready` 仍然只是夜间正式长窗前的 readiness gate，结论上限仍然只能是 `READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV`。
  - `H6.b.2.b` 仍是当前主线上唯一允许产出 `UNLOCK_G1` 的节点。


## 138. 本轮 Supervisor 文档补录记录（2026-03-09 19:26 CST）
- `TASK.md` 尾部检查结果：当前仍停留在 `H6.b.2.b.ready` 的 readiness gate 任务正文，尚无新的 Worker/Validator 追加反馈；因此本轮属于‘依据人类指令补录实验设计文档’，不是对当前 gate 的执行验收。
- 文档动作：已将 `CFITSIO 工作负载实验设计小节.md` 的遗漏内容合并进 `实验设计与指标清单.md`，补齐 `W4` 的真实 CFITSIO / FITS 工作负载设计、创建型/更新型负载、I/O 画像采集、CFITSIO 专项指标、最小落地包与有效性边界。
- 合并口径：
  - 保留原有 `W4` 在总实验蓝图中的位置，不单独拆出新的大章节；
  - 将 `CFITSIO` 内容内聚到 `W4`，避免实验设计分散在两个并列文档中；
  - 源文件 `CFITSIO 工作负载实验设计小节.md` 暂保留，作为独立草稿/历史来源，不做删除。
- 调度状态：`PLAN.md` 当前入口与 `TASK.md` 当前任务保持不变，仍为 `H6.b.2.b.ready`。
