# 三层矛盾统一图

```mermaid
flowchart TD
    I[接口层矛盾\n应用期待 open read write seek fsync close\n对象后端只提供 object API]
    S[语义层矛盾\n应用期待局部改写与阶段确认\n对象后端更偏向整对象与不可变发布]
    R[恢复层矛盾\n应用期待崩溃后回到最近已确认版本\n对象后端存在上传中间态和异步落后]
    I --> C[最小语义契约]
    S --> C
    R --> C
    C --> P[前端接纳语义]
    C --> B[阶段确认语义]
    C --> K[已确认版本安全]
```
