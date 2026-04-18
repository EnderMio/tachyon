# 模块—数据结构—可观测量映射图

```mermaid
flowchart LR
    subgraph M[运行模块]
        Shim[shim]
        Worker[worker]
        Recover[recover]
    end

    subgraph D[核心数据结构]
        FM[FileMeta\nsync_request_seq\nsync_ack_seq\nwrite_epoch]
        SB[SuperBlock\npage pool\nbackpressure gate\nowner tuple]
        MVH[ManifestVisibleHead\ngeneration\nvisible extents]
        BL[BackendBudgetLedger\nvisible retired orphan]
    end

    subgraph O[可观测量]
        Obs1[sync gap\nack errno\nwrite/commit lag]
        Obs2[dirty pages\nqueue depth\nbackpressure state]
        Obs3[recovery state\nsession_id\nREADY / SYNCING]
    end

    Shim --> FM
    Shim --> SB
    Worker --> MVH
    Worker --> BL
    Worker --> SB
    Recover --> SB
    Recover --> FM

    FM --> Obs1
    MVH --> Obs1
    SB --> Obs2
    BL --> Obs2
    SB --> Obs3
    FM --> Obs3
```
