#!/bin/bash

# 1. 加载环境变量
if [ -f "tachyon.env" ]; then
    source tachyon.env
else
    echo "Error: 'tachyon.env' not found. Create it from 'tachyon.env.example'."
    exit 1
fi

# 2. 启动 Recover Tool
exec ${TACHYON_BUILD_DIR}/src/tachyon_recover "$@"
