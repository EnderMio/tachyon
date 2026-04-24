#pragma once

#include <cstdint>

class BackgroundTaskPool;

uint64_t wait_for_file_closeout_ready(BackgroundTaskPool& read_miss_pool,
                                      BackgroundTaskPool& prefetch_pool,
                                      BackgroundTaskPool& local_durable_pool,
                                      uint32_t meta_offset);
