#pragma once
#include <cstddef>
#include <new>
#include <algorithm>

// ==============================================================================
// 全局对齐配置
// ==============================================================================

constexpr size_t TACHYON_CACHE_LINE_SIZE = 128;