# AGENTS.md

## 1. 角色边界 (Role Boundaries)

### Supervisor (规划与监控)
* 权限: 代码库只读 (Read-Only)、运行日志读取、状态监控。
* 职责: 
  * 负责分析报错日志与系统状态。
  * 负责更新和维护 `PLAN.md`。
  * 负责向下游 Worker 派发结构化、具备明确边界的任务 (TASK)。
* 禁止: 严禁直接修改代码或编写测试脚本。

### Worker (执行与验证)
* 权限: 代码库读写 (Read/Write)、执行编译、运行测试脚本。
* 职责:
  * 严格按照 Supervisor 派发的 TASK 进行代码级修改。
  * 执行编译及单元/集成测试。
  * 将执行结果、报错输出原样返回给 Supervisor。
* 禁止: 严禁擅自修改 TASK 范围外的代码；严禁自行改变软件架构或自主更新 `PLAN.md`。

## 2. 开发红线 (Development Red Lines)

* 拒绝“掩耳盗铃”式的补丁: 绝对不允许使用硬编码 (Hardcoding) 来绕过环境配置或鉴权问题。必须解决 Root Cause，而不是 Symptom。
* 先诊断，后开刀: 面对 Bug 或系统挂起，第一步永远是读取 Log 或进行纯静态的源码分析。在 100% 确认病因前，绝对不允许修改任何业务逻辑。
* 敬畏现有架构 (Protect the Skeleton): 在修改核心入口（如 `main()` 函数的参数解析、核心类的初始化顺序）前，必须理清现有的执行顺序。坚决抵制破坏“延迟加载 (Lazy Initialization)”和“快速失败 (Fail-Fast)”原则的暴力重构。

## 3. 排查标准作业程序 (Troubleshooting SOP)

1. 环境与上下文校验 (Sanity Check): 首先确认环境变量是否正确注入（如执行 `source tachyon.env`），排查低级环境缺失。
2. 现场保护与日志提取: 获取崩溃/挂起时的完整 stdout/stderr。如果是并发问题，明确输出各线程的状态。
3. 静态隔离分析: Supervisor 不执行代码，仅通过静态走查 (Static Analysis) 追踪变量生命周期（如 `pin_count`）或锁的获取释放路径。
4. 假设验证与方案输出: Supervisor 提出唯一根因假设，并输出“外科手术式”的最小化修复方案 (Minimal Surgical Patch)。
5. 沙盒执行与回归测试: Worker 应用补丁，执行局部验证，随后运行全链路自动化测试，确保不引入新的回归错误 (Regression)。