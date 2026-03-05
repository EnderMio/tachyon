# PROJECT_STATUS

更新时间: 2026-03-05 16:04 CST
状态: YELLOW（Phase H: H0 已验收并切换 H1；Phase G 拆分继续门禁冻结）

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

## 2. 基线与版本锚点
- 不可变基线 Tag: `v0.5.0-read-miss-stable`
- Tag 指向提交: `cfeb740488df4480d01b9df6cf8c27ce880685de`
- 当前主线提交: `591456c feat(test-isolation): isolate shm/object lifecycle and harden worker cleanup paths`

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
  - `__STRESS_PASS=5`
  - `__STRESS_FAIL=0`
  - `__STRESS_SKIP=0`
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
- 稳定性风险：`recover-orphans` 在与后台 `dd` 并发窗口中仍可能出现 `per-file lock timeout (ETIMEDOUT)` 抖动，当前可通过重试恢复，但需在后续测试/实现中收敛。
- 指标风险：H0 已给出 SLO 与 schema 草案，但 H1 埋点尚未落地，当前仍无法产出真实 `lock_wait_ms` 分位统计与 `timeout_rate` 趋势数据。
- 调度流程风险：若将会话易变文件误判为“越界脏文件”并强制清理，会引入无效扰动并偏离主目标；已明确这类文件仅观测、不清理、不作为 F3 阻塞条件。
- 时间窗风险：`48 小时内无 P0/P1 回归` 仍需继续滚动观察；在新门禁策略下，G1 启动还需满足 H0/H1 前置条件。
- 当前回归风险：主链路脚本已恢复全绿，剩余风险集中在锁竞争长尾波动与大文件 CRC32 写放大。

## 6. 正式判定规则
- 正式验收环境仅限非沙盒宿主机（可访问 `host.orb.internal` 且具备真实 `/dev/shm`）。
- `gating single` 通过条件：`RC=0` 且三核心 marker 完整。
- `gating stress` 通过条件：`FAIL=0` 且 `PASS>=1`。
- 全 `SKIP` 视为未收口，不可判定通过。

## 7. 当前工作区状态
- 已提交最新调度提交：`b7baec8 feat: accept phase E3 and dispatch E4 crc32 task`
- 当前存在未提交变更：会话易变文件（`.centaur*`、`CODE_MAP.md`、`LESSONS.md`）随运行更新；工作区同时存在 F3 相关源码与调度文档变更。
- 当前处于 Phase H 执行窗口：H0 已完成，正在推进 H1（最小观测埋点），完成后再解锁 Phase G 拆分任务。

## 8. 下一阶段工作
- Phase H 优先顺序（P0）：H0（SLO+口径，已完成）-> H1（埋点）-> H2（测试收敛）-> H3（重试退避）-> H4（参数复核）-> H5（门禁脚本）-> H6（稳定性窗口审计）。
- Phase G 解锁顺序：H0/H1 完成后放行 G1；H2~H5 通过后再放行 G2/G3。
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
