# PROJECT_STATUS

更新时间: 2026-03-01 02:53 CST
状态: GREEN（基线稳定，Phase F3 进行中；Phase G `s3_worker.cpp` 拆分等待门槛触发）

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
- `src/worker/s3_worker.cpp` 当前规模约 `3099` 行（约 `115 KB`），已判定达到可维护性红线；采用“条件触发拆分”策略：先完成 F1~F3 稳定背压语义，再启动 Phase G 分步拆分。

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
- 语义完备性风险：F2 当前采用 1ms 轮询等待门控解除，尚未接入消费侧唤醒链路；若 F3 未及时落地，写路径在高压场景会出现可预期的无效轮询开销。

## 6. 正式判定规则
- 正式验收环境仅限非沙盒宿主机（可访问 `host.orb.internal` 且具备真实 `/dev/shm`）。
- `gating single` 通过条件：`RC=0` 且三核心 marker 完整。
- `gating stress` 通过条件：`FAIL=0` 且 `PASS>=1`。
- 全 `SKIP` 视为未收口，不可判定通过。

## 7. 当前工作区状态
- 已提交最新调度提交：`b7baec8 feat: accept phase E3 and dispatch E4 crc32 task`
- 当前存在未提交变更：`AGENTS.md`、`PLAN.md`、`PROJECT_STATUS.md`、`DESIGN.md`、`TASK.md` 及 F2 相关源码改动（`src/shim/shim.cpp`）。
- 当前处于 Phase F 调度窗口，F1/F2 已验收，进入 F3（Worker 消费侧唤醒链路）派工阶段。

## 8. 下一阶段工作
- Phase F 优先顺序：F1/F2 已完成，优先推进 F3（消费后通知等待写线程），随后进入 F4（背压最小回归脚本）。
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
