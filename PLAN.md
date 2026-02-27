# PLAN.md

## 已验证事实 (Verified Facts)

* 底层内存基建: 共享内存池 (`/dev/shm`) 创建与挂载正常，RingBuffer 消息传递机制稳定。
* Shim 拦截与高压写入: `libtachyon_shim.so` 能成功拦截 `dd` 写入并以极高带宽将数据切片存入共享内存。
* 配置防御层: `TachyonConfig` 具备完善的 Fail-Fast 机制，环境变量缺失时立刻 `std::abort()`，并能正确执行协议头标准化（HTTP scheme normalization）。
* 网络与云存储底座: Worker 能动态加载配置，成功连接 SeaweedFS (S3)，不再掩盖真实的底层网络异常。
* 并发控制与内存回收: 分块上传 (MPU) 逻辑运作正常。已通过严格的作用域控制和 `mpu_part_pool.wait_for_file` 屏障，彻底修复了 `pin_count=1` 导致的并发析构竞态崩溃。
* 孤儿恢复机制 (Recovery CLI): 独立的 `tachyon_recover` 工具架构已修复，完全遵循“先解析参数后按需连网”的原则，能够精准识别 SHM 中的 `DIRTY` 孤儿文件并成功将其推送到云端。
* 自动化测试解析层: `test_recovery_auto.sh` 已能正确剥离 ANSI 颜色码并精准提取状态。此前的 403 假阴性报错已成功修复，目前已替换为标准的 AWS CLI，上下文凭证注入与优雅降级机制运作正常。
* 架构静态审计: 已完成针对 config, shim, worker, tachyon_recover 的静态只读审计。发现了若干可能导致死锁、内存泄漏和数据损坏的高危架构缺陷。

## 当前阻碍/Bug (Current Obstacle)

* 业务功能层面已出现真实 non-skip PASS，当前阻碍已从“核心状态机回归”降级为“验收稳定性与证据一致性收口”。
* 主要风险集中在外部依赖抖动（S3/SeaweedFS 可用性）与历史日志污染导致的判定偏差。

## 下一步排查计划 (Next Step Troubleshooting Plan)

* 目标：完成 READ_MISS 验收体系收口，不改业务代码。
* 验收策略：
  * `gating single`：正式判定主依据，要求核心 marker 完整。
  * `gating stress`：正式判定主依据，统计通过线保持不变。
  * `diagnostic single`：仅在需要时用于排障参考，不参与最终通过判定。
* 证据策略：
  * 每轮独立 `RUN_ID` 与 `LOG_DIR`，避免跨轮日志复用。
  * `SKIP(77)` 仅允许外部不可用语义（DNS/连接拒绝/连接超时/503/504）。

## 非沙盒验收准则 (Non-Sandbox Acceptance Criteria)

* 验收命令必须在非沙盒宿主机执行（可访问 `host.orb.internal`，并具备 `/dev/shm` 真实权限）。
* 沙盒运行结果仅用于调试，不作为最终验收依据。
* 若任一步骤误在沙盒执行，必须整套 `single + stress` 在非沙盒重跑后再出结论。

## 收口步骤 (Closure Steps)

1. 在非沙盒执行 `gating single`：
   `READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh | tee /tmp/read_miss_single_gating.out`
2. 在非沙盒执行 `gating stress`：
   `READ_MISS_MODE=gating READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh | tee /tmp/read_miss_stress_gating.out`
3. 必要时执行 `diagnostic single`（仅排障）：
   `READ_MISS_MODE=diagnostic bash tests/scripts/test_read_miss_rollback.sh | tee /tmp/read_miss_single_diagnostic.out`
4. 最终通过线保持：`FAIL=0 且 PASS>=1`；若 `PASS=0`（即使 `FAIL=0`）判定为未收口。
