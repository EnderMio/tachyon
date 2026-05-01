#pragma once

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

class PageAllocator;
class SharedMemoryManager;
struct FileMeta;
struct SuperBlock;

namespace tachyon::core::local_wal {

enum class LoadStatus : uint8_t {
    OK = 0,
    IO_ERROR = 1,
    CORRUPTED = 2,
};

struct WriteRange {
    uint64_t file_offset{0};
    uint32_t write_epoch{0};
    std::vector<char> data;
};

struct AppendRequest {
    uint32_t file_id{0};
    uint64_t tx_id{0};
    uint64_t visible_file_size{0};
    std::vector<WriteRange> writes;
};

struct DurableRangeRef {
    uint32_t file_id{0};
    uint64_t tx_id{0};
    uint64_t wal_record_offset{0};
    uint64_t wal_payload_offset{0};
    uint64_t wal_payload_length{0};
    uint64_t logical_offset{0};
    uint64_t logical_length{0};
    uint32_t write_epoch{0};
};

struct AppendResult {
    uint64_t wal_record_offset{0};
    std::vector<DurableRangeRef> refs;
};

struct CommittedTransaction {
    uint32_t file_id{0};
    uint64_t tx_id{0};
    uint64_t visible_file_size{0};
    std::vector<WriteRange> writes;
};

struct ReplayState {
    std::vector<CommittedTransaction> transactions;
};

struct LoadResult {
    LoadStatus status{LoadStatus::OK};
    bool ignored_torn_tail{false};
    std::string message;
};

struct ApplyResult {
    size_t transaction_count{0};
    bool ignored_torn_tail{false};
};

struct RetentionResult {
    uint64_t segments_examined{0};
    uint64_t segments_removed{0};
    uint64_t bytes_removed{0};
    uint64_t active_segment_base_offset{0};
};

struct SegmentStats {
    uint64_t segment_count{0};
    uint64_t logical_bytes{0};
    uint64_t allocated_bytes{0};
    uint64_t active_segment_base_offset{0};
};

std::filesystem::path default_local_wal_path(const std::string& shm_name);

bool append_transaction(const std::filesystem::path& wal_path,
                        const AppendRequest& request,
                        AppendResult* out_result,
                        std::string* error);

bool append_transaction(const std::filesystem::path& wal_path,
                        const AppendRequest& request,
                        std::string* error);

LoadResult load_replay_state(const std::filesystem::path& wal_path,
                             ReplayState* out_state);

LoadResult load_durable_range_refs(const std::filesystem::path& wal_path,
                                   std::vector<DurableRangeRef>* out_refs);

bool read_durable_range_ref(const std::filesystem::path& wal_path,
                            const DurableRangeRef& ref,
                            std::vector<char>* out_bytes,
                            std::string* error);

bool prune_reclaimable_segments(const std::filesystem::path& wal_path,
                                const std::vector<DurableRangeRef>& protected_refs,
                                RetentionResult* out_result,
                                std::string* error);

bool read_segment_stats(const std::filesystem::path& wal_path,
                        SegmentStats* out_stats,
                        std::string* error);

uint64_t effective_segment_bytes();

bool replay_transactions_to_shared_memory(SharedMemoryManager& shm,
                                          const SuperBlock* sb,
                                          FileMeta* metas,
                                          PageAllocator& allocator,
                                          const ReplayState& state,
                                          std::string* error);

bool load_and_replay_to_shared_memory(const std::filesystem::path& wal_path,
                                      SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* metas,
                                      PageAllocator& allocator,
                                      ApplyResult* out_result,
                                      std::string* error);

}  // namespace tachyon::core::local_wal
