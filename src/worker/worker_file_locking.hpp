#pragma once

#include <string>

#include "core/per_file_rwlock.hpp"

struct SuperBlock;

void print_worker_lock_timing();

bool acquire_per_file_write_guard(PerFileRWLockTable* lock_table,
                                  const SuperBlock* sb,
                                  uint32_t meta_offset,
                                  const char* reason_tag,
                                  PerFileWriteGuard* out_guard);

bool acquire_per_file_write_guard_with_obs(PerFileRWLockTable* lock_table,
                                           const SuperBlock* sb,
                                           uint32_t meta_offset,
                                           const char* reason_tag,
                                           const char* legacy_tag,
                                           const char* phase,
                                           const std::string& path,
                                           int retry_idx,
                                           int retry_max,
                                           PerFileWriteGuard* out_guard);

bool acquire_per_file_write_guard_with_obs_retry(PerFileRWLockTable* lock_table,
                                                 const SuperBlock* sb,
                                                 uint32_t meta_offset,
                                                 const char* reason_tag,
                                                 const char* legacy_tag,
                                                 const char* phase,
                                                 const std::string& path,
                                                 int retry_max,
                                                 int retry_backoff_ms,
                                                 PerFileWriteGuard* out_guard);
