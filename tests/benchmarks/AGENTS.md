# tests/benchmarks AGENTS

Scope: `tests/benchmarks/**`

## OVERVIEW

性能 harness 目录，Python runner 驱动 C++ benchmark 二进制、worker 或 shim 启动链，以及结构化 run artifacts。

## WHERE TO LOOK

| Task | Location | Notes |
| --- | --- | --- |
| General suite | `run_suite.py` | worker/shim + `perf stat` orchestration |
| Thesis suite | `run_thesis_final_suite.py` | 默认 artifact root 与 protocol sample 规划 |
| CFITSIO suite | `run_cfitsio_suite.py` | 默认 artifact root 与 case matrix |
| Benchmark binaries | `*.cpp` | `fits_real_world_bench`, `thesis_io_workload`, `raw_s3_bench` |

## COMMANDS

```bash
python3 tests/benchmarks/run_suite.py --help
python3 tests/benchmarks/run_thesis_final_suite.py --help
python3 tests/benchmarks/run_cfitsio_suite.py --help
```

## CONVENTIONS

- 默认产物根是 `tests/benchmarks/runs/<run_id>`，除非 runner 显式覆盖。
- runner 可能启动 `tachyon_worker`、调用 `run_shim.sh`、采集 `perf` 指标。修改时保持 setup 与 cleanup 对称。
- emitted CSV、JSON、text 字段是上层 suite 与 evidence collector 的契约，不是私有日志。
- benchmark runner 首先是性能 harness。保持 warmup、repeat、measured sample 语义稳定。

## ANTI-PATTERNS

- 不要把 benchmark runner 改造成通用功能 smoke test。
- 不要轻易改默认输出目录、summary 字段名或 `perf` event 集。
- 不要在失败路径遗留 background worker 或 noisy-neighbor stressor。
