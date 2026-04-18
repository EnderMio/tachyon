# 最小语义契约层级图

```mermaid
flowchart TD
    A[前端接纳语义\nwrite 返回前 数据已进入受管状态\n不会把成功仅建立在网络完成之上]
    B[阶段确认语义\nsync_request_seq / sync_ack_seq\n把阶段边界变成可判定确认点]
    C[已确认版本安全\n故障或恢复之后\n回到最近已确认版本]
    A --> B --> C
```
