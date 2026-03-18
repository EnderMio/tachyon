# Seaweed Empty Volume Prune Runbook

## 背景

- 仅清理 `tachyon/*` 测试对象和 multipart upload 时，SeaweedFS 仍可能保留大量 `FileCount=0` 的空 volume。
- 这些空 volume 的 `*.dat` 文件会继续占用预分配磁盘块，表现为：对象已经清空，但 volume 目录空间几乎不回升。
- `tests/scripts/longtest_common.py` 现在会在 **对象清理完成后、磁盘仍低于 free-space floor 时**，自动尝试清理 `S3_BUCKET` 对应 collection 的空 volume，然后才回退到 `vacuum`。

## 当前实现

- 发现阶段：通过 Seaweed master 的 `/vol/status?pretty=y` 枚举 volume，并只筛选 `collection == S3_BUCKET` 且 `FileCount == 0` 的候选卷。
- 定位阶段：通过 `/dir/lookup?volumeId=<id>` 获取目标 volume server 的 `grpcPort`。
- 删除阶段：使用 `curl --http2-prior-knowledge` 直接调用 `volume_server_pb.VolumeServer/VolumeDelete`，并固定带 `only_empty=true`，避免误删非空卷。
- 复核阶段：删除后重新枚举空卷候选，并重新采样 `volume_free_bytes_after`。

## 手工执行命令

```bash
source "/Users/ender/Workspace/Tachyon/tachyon.env"
export LONGTEST_SEAWEED_VOLUME_DIR="/Users/ender/Workspace/.seaweed-extra-volume"
export LONGTEST_SEAWEED_MASTER_URL="http://host.orb.internal:9333"
python3 tests/scripts/cleanup_seaweed_s3.py \
  --required-free-gib 64 \
  --output-dir "/Users/ender/Workspace/Tachyon/.worktrees/fix-lt2-prethrottle/.tachyon-validation/maintenance/seaweed_cleanup_empty_volume_prune_20260318" \
  --run-id seaweed_cleanup_empty_volume_prune_20260318
```

## 关键环境变量

- `LONGTEST_SEAWEED_PRUNE_EMPTY_VOLUMES=0`：禁用空卷 prune，保留原有对象清理 + vacuum 行为。
- `LONGTEST_SEAWEED_EMPTY_VOLUME_COLLECTION=<collection>`：覆盖默认 collection；默认取 `S3_BUCKET`。
- `LONGTEST_SEAWEED_EMPTY_VOLUME_DELETE_TIMEOUT_SEC=<sec>`：单卷删除超时；默认 `20` 秒。
- `LONGTEST_SEAWEED_MASTER_URL=<url>`：显式指定 master，例如 `http://host.orb.internal:9333`。
- `LONGTEST_SEAWEED_VOLUME_DIR=<path>`：显式指定 volume 目录，用于 free-bytes 复核。

## 报告字段

- `empty_volume_prune_status`：`not_run` / `disabled` / `ok` / `error`
- `empty_volume_collection`：本次 prune 针对的 collection（默认取 `S3_BUCKET`）
- `empty_volume_candidate_count`：删前空卷数量
- `empty_volume_deleted_count`：实际成功删除数量
- `empty_volume_remaining_candidate_count`：删后残留空卷数量
- `empty_volume_delete_error_count`：删除失败的空卷数量
- `empty_volume_free_bytes_before` / `empty_volume_free_bytes_after`：删前删后可用空间

`cleanup_seaweed_s3.py` 的 `status.env` 也会同步导出：

- `SEAWEED_CLEANUP_EMPTY_VOLUME_PRUNE_STATUS`
- `SEAWEED_CLEANUP_EMPTY_VOLUME_COLLECTION`
- `SEAWEED_CLEANUP_EMPTY_VOLUME_CANDIDATE_COUNT`
- `SEAWEED_CLEANUP_EMPTY_VOLUME_DELETED_COUNT`
- `SEAWEED_CLEANUP_EMPTY_VOLUME_REMAINING_COUNT`
- `SEAWEED_CLEANUP_EMPTY_VOLUME_DELETE_ERROR_COUNT`

## 本次验证证据（2026-03-18）

- 报告路径：`.tachyon-validation/maintenance/seaweed_cleanup_empty_volume_prune_20260318/seaweed_s3_cleanup.json`
- 清理 collection：`tachyon-data`
- 删除空卷：`132`
- 删除后剩余空卷：`0`
- 可用空间：`30218309632` -> `170879004672`
- 回收空间：`140660695040` bytes
- 目录占用：`281G` -> `149G`

## 处理原则

- 只删 `FileCount=0` 的空卷；不碰非空卷，也不碰非目标 collection。
- 如果 `empty_volume_prune_status=error`，先看 `empty_volume_delete_errors`，不要直接继续 LT2 长测。
- 如果 `empty_volume_remaining_candidate_count>0`，说明删卷没有形成闭环，应先排查 volume server / gRPC 连通性，再继续跑压测。
