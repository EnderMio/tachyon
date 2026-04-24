# DESIGN

更新时间: 2026-03-29 19:30 CST

## 1. 产品意图与架构边界

- Tachyon 是 `CMake + C++20` 的 `LD_PRELOAD` 存储 shim，目标是在不改业务应用的前提下，把 POSIX I/O 重定向到共享内存数据面，并由后台链路把数据持久化到对象存储。
- 活动主链路分为三部分：`src/shim/` 负责拦截与前台语义，`src/core/` 负责共享内存 ABI、布局、分配器与锁原语，`src/worker/` 和 `src/tools/` 负责上传、恢复与诊断。
- 设计目标是保持透明性、崩溃后可恢复、并发下可诊断，且不让测试或运维接口篡改产品语义。

## 2. 共享内存 ABI 与布局约束

- `SuperBlock`、`FileMeta`、锁表和 ring buffer 都属于共享内存 ABI，字段布局、偏移、对齐和 padding 变化都必须视为兼容性事件。
- 新增元数据时，优先复用预留区或显式扩展版本边界，不能默默改变既有对象的相对布局。
- `meta_offset` 是跨 shim、worker、recover 协同的稳定寻址键。解析入口应集中，避免不同路径各自计算偏移后出现分叉。
- 任何依赖共享内存格式化的默认值都必须保持可复算。例如 `per_file_locking_enabled=0`、背压 no-op 默认值、CRC 初始状态，都要在格式化路径显式初始化。

## 3. 锁顺序与恢复原语

- 锁顺序是硬约束。禁止“持有 `allocator_lock` 再等待 Per-File 锁”，违例应 fail-fast，并保留可诊断错误语义，典型为 `errno=EDEADLK`。
- 网络调用必须在 `allocator_lock` 临界区外执行。上传、complete、recover 等慢路径不能扩大共享内存临界区。
- Per-file 锁超时语义应统一，典型为 `errno=ETIMEDOUT`。不要让同一类争用在不同入口映射成不同错误。
- 恢复相关原语只用于恢复或上传收敛，不应用来重写前台正常 I/O 语义。`recover-orphans`、clean 标记、dirty 扫描、提交前一致性检查都属于 recovery-only primitives。
- `fsync`、`FILE_CLOSE`、`EMERGENCY_LOCAL_DURABLE_STAGE` 这类显式同步屏障可以触发上传收敛。普通 `WRITE_PAGE` 背景路径应避免直接和前台写路径竞争同一把写锁。

## 4. CRC 一致性约束

- CRC 元数据至少包含值、对应文件长度和可见性状态。活动语义保留 `reset`、`invalidate`、`publish`、`load` 这组原语边界。
- 计算模型基于文件快照，而不是基于瞬时页遍历副作用。排序后的逻辑内容必须与文件语义一致，洞洞区域按零填充，空文件 CRC 为 `0`。
- 写路径遵循“先失效，后发布”。崩溃或信号中断时，CRC 状态最多降级为 `UNKNOWN`，不能保留陈旧 `VALID` 快照。
- 上传前或恢复前的 precheck 必须复用同一套比较规则。CRC 计算失败归类 `errno=EIO`，CRC 失配归类 `errno=EILSEQ`。
- 缺失历史 CRC 元数据时允许 `seed-on-missing` 兼容路径，但一旦进入有效态，后续比较必须严格。

## 5. 背压语义

- 背压配置由共享内存水位与门状态表达，核心字段是 `backpressure_high_watermark_pages`、`backpressure_low_watermark_pages` 和 `backpressure_gate_state`。
- 默认值必须保持 no-op，避免未配置场景改变写路径行为。典型默认是高低水位均等于 `total_pages`，`gate_state=DISABLED`。
- `DISABLED`、`OPEN`、`THROTTLED` 的状态语义必须稳定。`DISABLED` 直接放行，`OPEN` 允许继续写入，`THROTTLED` 表示写路径进入受控等待。
- 等待逻辑不能在 `allocator_lock` 临界区内 sleep 或阻塞。背压只读取快照，不持锁等待。
- 可观测 marker 需要稳定，尤其是 `event=enter_throttled`、`event=exit_throttled`、`event=timeout`，以及 recover stats 里的 `[Stats][Backpressure] ... no_op=...`。

## 6. 前台语义一致性

- 只读路径和存在性检查必须保持一致。`access/stat/open/read` 对同一对象不能给出互相矛盾的答案。
- `UNKNOWN_SENTINEL` 只允许在存在性已受控的前提下出现，例如 preload 命中或远端 HEAD 成功。不能把真实缺失对象伪装成“未知大小但存在”。
- `read_miss` 负责拉取已确认存在对象的大小与内容，不负责替代存在性判定。
- `fclose`、read-miss、recover 等异步路径如果需要测试同步效果，应在测试层引入显式屏障，而不是把产品 API 偷偷改成强同步语义。

## 7. Benchmark 与形式化检查接口

- benchmark harness 首先是性能 harness，不是通用功能 smoke。保持 warmup、repeat、measured sample 语义稳定。
- 默认 benchmark artifact root 仍是 `tests/benchmarks/runs/<run_id>`，除非具体 runner 明确覆盖。
- benchmark runner 若会启动 `tachyon_worker`、调用 `run_shim.sh` 或采集 `perf`，setup 与 cleanup 必须对称，不能在失败路径遗留后台进程或 stressor。
- emitted CSV、JSON、text summary 字段属于上层 suite 和证据采集器契约，不应随意改名。`PR` 层 smoke 可 `repeat=1`，更高层门禁应保持 `repeat>=3` 并保留 `median+p95+p99`。
- 形式化检查当前以 `tests/formal/h5i_model_check.py` 为基线。活动约束是保持 invariant ID、输出 schema 和 `H5I_*` markers 稳定、deterministic、machine-readable。
- `H5I_MODEL_CHECK_PASS`、`H5I_STATE_SPACE_SIZE`、`H5I_INVARIANTS_CHECKED`、`H5I_TRANSITIONS_DEFINED`、`H5I_TRANSITIONS_COVERED`、`H5I_COUNTEREXAMPLE_COUNT` 这类输出属于契约接口，不是随手可改的调试文案。

## 8. 长期技术红线

- 保持 Lazy Initialization 与 Fail-Fast。初始化顺序、格式化时机、错误退出路径不能被文档外的便利改动破坏。
- 不要弱化 ABI 敏感区、锁序纪律、恢复专用原语或 CRC 可见性约束来换取表面通过。
- 不要把历史迁移流程重新写回活动设计文档。需要历史背景时，查仓库历史或相关 review 文档。
