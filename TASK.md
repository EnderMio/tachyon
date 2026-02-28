# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 Phase F / F1（M1 水位观测与门控元数据）已验收并标记为 `[x]`。当前进入 **Phase F / F2（M2 Shim 写路径背压原型）**：在不破坏现有锁顺序与默认兼容语义的前提下，把“高水位阻塞、低水位解除、超时失败”接入 `shim` 写路径，并提供可审计 marker。

## 执行步骤
1. 先做静态诊断：梳理 `src/shim/shim.cpp` 中 `shim_fwrite` 的写入主循环、RingBuffer push 重试点、`allocator_lock`/Per-File 锁顺序约束，明确背压等待应插入的位置（禁止在持 `allocator_lock` 时等待）。
2. 落地 F2 最小补丁（仅 Shim 写路径，不进入 Worker 通知链路）：
   - 将 F1 的背压元数据接入写路径判定，形成“高水位进入 THROTTLED、低水位恢复 OPEN”的门控逻辑；
   - 引入统一等待超时语义（超时返回 `-1` 且 `errno=ETIMEDOUT`）；
   - 默认配置保持兼容：未显式启用背压门控时行为等价于当前基线（no-op）。
3. 完善可观测性：
   - 保留并复用 `[Stats][Backpressure] ...` marker；
   - 新增/补齐 Shim 侧背压 marker（至少覆盖“进入门控”“解除门控”“超时失败”三类事件，格式可 grep）。
4. 做最小防回归验证并附原样输出：
   - `cmake -S . -B build`
   - `cmake --build build -j`
   - `bash -n tests/scripts/test_crc32_guard.sh`
   - `source tachyon.env && export TACHYON_BP_HIGH_PAGES=0 TACHYON_BP_LOW_PAGES=0 TACHYON_BP_WAIT_TIMEOUT_MS=50; ./run_shim.sh ./build/tests/demo_write_simple /tachyon/f2_timeout_probe "bp-f2"; echo "__WRITE_RC=$?"`
   - `source tachyon.env && rm -f /dev/shm/tachyon_shm_pool >/dev/null 2>&1 || true; ./build/src/tachyon_worker >/tmp/tachyon_worker_f2.log 2>&1 & WPID=$!; sleep 2; ./build/src/tachyon_recover stats; RC=$?; kill -9 $WPID >/dev/null 2>&1 || true; wait $WPID 2>/dev/null || true; echo "__STATS_RC=$RC"`

## 验收标准
- [ ] 已在 F2 范围内实现 Shim 写路径背压原型：高水位触发门控、低水位解除门控、超时失败语义统一为 `ETIMEDOUT`。
- [ ] 未破坏既有锁序红线：不存在“持 `allocator_lock` 等待背压门控/Per-File 锁”的路径。
- [ ] 默认兼容语义保持 no-op；仅在背压门控显式启用/触发条件成立时改变写入行为。
- [ ] `tachyon_recover stats` 与 Shim 日志可见背压 marker，且包含至少一条超时路径证据。
- [ ] 构建与最小验证命令完成，并附关键输出（包含 `__WRITE_RC`、`__STATS_RC` 与背压相关 marker 行）。
- [ ] 必须修改（或新增）与 F2 直接相关文件：`src/shim/shim.cpp`（必要时可扩展 `src/core/config.*` 或 `src/core/backpressure.hpp` 以承载配置/辅助逻辑）。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
