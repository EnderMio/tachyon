# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 Phase F / F2（M2 Shim 写路径背压原型）已验收并标记为 `[x]`。当前进入 **Phase F / F3（M3 Worker 消费侧唤醒链路）**：在不破坏既有锁序约束的前提下，让 Worker 在消费/回收后主动推动背压门控恢复，并让 Shim 侧等待从“纯轮询”升级为“可通知唤醒 + 超时兜底”。

## 执行步骤
1. 先做静态诊断并在反馈中给出证据（文件 + 行号）：
   - 梳理 `src/worker/s3_worker.cpp` 中会导致 `used_pages` 下降的消费/回收路径（至少覆盖 `FILE_CLOSE` 回收与自适应驱逐路径）。
   - 梳理 `src/shim/shim.cpp` 当前 `wait_for_backpressure_gate_open()` 的等待点，明确可插入“被动唤醒”机制的位置。
2. 落地 F3 最小补丁（保持外科化改动）：
   - 在 Worker 消费侧新增统一 helper：当 `gate_state=THROTTLED` 且 `used_pages < low_watermark` 时，原子切换 `gate_state -> OPEN`，并输出可 grep marker。
   - 为等待写线程增加“通知”机制（优先复用 C++20 `atomic::wait/notify_all` 或同等轻量方案）；Shim 等待路径保留超时兜底（`ETIMEDOUT`）与兼容 no-op 语义。
   - 禁止在持有 `allocator_lock` 或 Per-File 锁时执行阻塞等待；通知动作不得引入新的锁序环。
3. 完善可观测性（至少新增以下 marker）：
   - Worker 侧：`[Worker][Backpressure] event=notify_open ...`
   - Shim 侧：`[Shim][Backpressure] event=wakeup ...`（可与现有 `event=timeout` 并存）
4. 做最小防回归验证并附原样输出：
   - `cmake -S . -B build`
   - `cmake --build build -j`
   - `bash -n tests/scripts/test_crc32_guard.sh`
   - `source tachyon.env && export TACHYON_BP_HIGH_PAGES=0 TACHYON_BP_LOW_PAGES=0 TACHYON_BP_WAIT_TIMEOUT_MS=80; ./run_shim.sh ./build/tests/demo_write_simple /tachyon/f3_timeout_probe "bp-f3"; echo "__WRITE_RC=$?"`
   - `source tachyon.env && rm -f /dev/shm/tachyon_shm_pool >/dev/null 2>&1 || true; ./build/src/tachyon_worker >/tmp/tachyon_worker_f3.log 2>&1 & WPID=$!; sleep 2; ./build/src/tachyon_recover stats; RC=$?; kill -9 $WPID >/dev/null 2>&1 || true; wait $WPID 2>/dev/null || true; echo "__STATS_RC=$RC"`
   - `rg -n "\[Worker\]\[Backpressure\]|\[Shim\]\[Backpressure\]" /tmp/tachyon_worker_f3.log || true`

## 验收标准
- [ ] 已实现 F3 范围内的消费侧唤醒链路：Worker 在消费/回收后可推动 `THROTTLED -> OPEN`，且等待写线程可被通知唤醒（非纯轮询）。
- [ ] 锁序红线未破坏：不存在“持 `allocator_lock` 或 Per-File 锁进行阻塞等待”的路径。
- [ ] 默认兼容语义保持 no-op：`gate_state=DISABLED` 时行为与当前基线一致。
- [ ] Shim 与 Worker 日志均可观测到背压 marker（至少包含 `event=notify_open` 与 `event=wakeup/timeout` 证据之一）。
- [ ] 构建与最小验证命令完成，并附关键输出（包含 `__WRITE_RC`、`__STATS_RC` 与背压 marker 行）。
- [ ] 必须修改（或新增）与 F3 直接相关文件：`src/worker/s3_worker.cpp`（必要时可扩展 `src/shim/shim.cpp`、`src/core/backpressure.hpp`、`src/core/layout.hpp` 以承载通知机制）。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
