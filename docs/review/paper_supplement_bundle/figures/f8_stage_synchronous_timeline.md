# 阶段同步型工作负载时间线图

```mermaid
sequenceDiagram
    participant App as 应用
    participant Shim as tachyon_shim
    participant Worker as tachyon_worker
    participant Store as 对象后端

    rect rgb(245,245,245)
    Note over App,Store: 阶段 N：持续修改
    App->>Shim: open / write / seek / read
    Shim-->>App: 前端接纳成立
    Shim->>Worker: WRITE_PAGE 事件持续发布
    Worker->>Store: 后台异步上传与发布
    end

    rect rgb(255,248,235)
    Note over App,Store: 阶段边界：确认锚点
    App->>Shim: fsync / close
    Shim->>Worker: FSYNC / FILE_CLOSE
    Worker->>Store: 收敛未完成上传
    Worker-->>Shim: sync_ack_seq 推进
    Shim-->>App: 阶段确认返回
    end

    rect rgb(245,255,245)
    Note over App,Store: 阶段后：结果可校验
    App->>Shim: 下一阶段继续读写
    App->>App: 文件级校验 / 下游消费
    end
```
