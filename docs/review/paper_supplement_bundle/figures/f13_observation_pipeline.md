# 实验观测框架图

```mermaid
flowchart LR
    W[workload / benchmark / longtest] --> R[运行时产物\npool_timeseries\nmechanism_timeseries\ntail_latency\nphase snapshots]
    R --> P[解析与汇总\nbuild_paper_supplement_bundle.py]
    P --> T[表\nT1-T6 / D2 / D4]
    P --> F[图\nF1-F5 + 新增补图]
    P --> I[索引\nbundle_index / data_index / D1]
    R --> A[review 审计文档\nartifact dictionary / runtime audit]
```
