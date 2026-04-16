# F3 恢复流程图

```mermaid
flowchart LR
    Crash[owner lost or stale] --> Detect[recover inspects owner tuple]
    Detect --> Session[decide takeover and keep old session_id until recovery finishes]
    Session --> Sweep[recover orphan pages and anchor to latest committed object state]
    Sweep --> Restart[new worker starts]
    Restart --> Rotate[session_id changes on restart-ready]
    Rotate --> Ready[state returns to READY]
```
