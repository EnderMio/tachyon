#!/bin/bash

__tachyon_build_dir_override="${TACHYON_BUILD_DIR:-}"

# 1. 加载环境变量 (确保脚本在项目根目录运行，或者使用绝对路径)
if [ -f "tachyon.env" ]; then
    source tachyon.env
else
    echo "Error: 'tachyon.env' not found. Create it from 'tachyon.env.example' and run from project root."
    exit 1
fi
if [ -n "${__tachyon_build_dir_override}" ]; then
    export TACHYON_BUILD_DIR="${__tachyon_build_dir_override}"
fi

# 2. 启动 Worker
echo "[Script] Starting Tachyon Worker..."
echo "[Script] S3 Target: $S3_BUCKET @ $S3_ENDPOINT"

exec ${TACHYON_BUILD_DIR}/src/tachyon_worker "$@"
