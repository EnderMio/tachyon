#!/bin/bash

__tachyon_build_dir_override="${TACHYON_BUILD_DIR:-}"

# 1. 加载环境变量
if [ -f "tachyon.env" ]; then
    source tachyon.env
else
    echo "Error: 'tachyon.env' not found. Create it from 'tachyon.env.example'."
    exit 1
fi
if [ -n "${__tachyon_build_dir_override}" ]; then
    export TACHYON_BUILD_DIR="${__tachyon_build_dir_override}"
fi

# 2. 设置 LD_PRELOAD
export LD_PRELOAD=${TACHYON_BUILD_DIR}/src/libtachyon_shim.so

# 3. 运行用户命令
# 检查是否有命令传入
if [ $# -eq 0 ]; then
    echo "Usage: $0 <command> [args...]"
    exit 1
fi

echo "[Script] Running with Tachyon Shim: $@"
exec "$@"
