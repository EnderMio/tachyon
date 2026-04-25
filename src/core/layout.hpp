#pragma once
#include <atomic>
#include <algorithm>
#include <cstdint>
#include "core/config.hpp"
#include "core/spinlock.hpp"
#include "core/constants.hpp"
#include "core/ring_buffer.hpp"

constexpr uint32_t TACHYON_MAGIC = 0x54414348;
constexpr uint32_t TACHYON_SHM_ABI_VERSION = 5;
constexpr uint32_t TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES = 16 * 1024;
constexpr uint32_t TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS = 4;
constexpr uint32_t TACHYON_LOCAL_DURABLE_DIRTY_MAX_CHUNKS =
    TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS * 64;

// 共享内存生命周期状态机
enum class SharedMemoryState : uint32_t {
    UNKNOWN = 0,      // 非法状态
    FORMATTING = 1,   // 正在格式化内存结构 (此时 Magic 可能有效但结构不完整)
    SYNCING = 2,      // 正在从 S3 同步元数据 (Shim 的 fopen 必须阻塞)
    READY = 3,        // 系统正常运行 (Shim 可全速运行)
    DRAINING = 4,     // 正在停机 (拒绝新写入，允许读取/上传)
    CORRUPTED = 0xFF  // 损坏状态 (需人工干预)
};

// 写入背压门控状态 (F1: 仅元数据/观测，默认禁用)
enum class BackpressureGateState : uint32_t {
    DISABLED = 0,  // no-op compatibility mode
    OPEN = 1,      // backpressure enabled, writes allowed
    THROTTLED = 2  // backpressure enabled, writes throttled
};

enum class PressureAuthorityOwner : uint32_t {
    NONE = 0,
    WORKER = 1,
};

enum class PressureAuthorityPhase : uint32_t {
    IDLE = 0,
    THROTTLED = 1,
    TERMINAL = 2,
};

enum class PressureAuthorityTerminalOutcome : uint32_t {
    NONE = 0,
    OPEN = 1,
    EXPLICIT_FAIL = 2,
};

// 页面状态枚举
enum class PageState : uint32_t {
    FREE = 0,       // 未分配，在 FreeList 中
    ALLOCATED = 1,  // 已分配给某个文件，但数据尚未写入
    FETCHING = 2,   // [新增] 缺页中断处理中：Worker 正在从 S3 下载数据
    READY = 3       // 数据已就绪 (包含脏数据或已同步数据)
};

// 详细错误码定义
enum class TachyonError : uint32_t {
    NONE = 0,
    S3_AUTH_FAILED = 1001,
    S3_BUCKET_NOT_FOUND = 1002,
    S3_NETWORK_ERROR = 1003,
    WORKER_CRASHED = 2001,
    VERSION_MISMATCH = 3001
};

enum class ManifestCutoverMode : uint32_t {
    UNKNOWN = 0,
    ONE_SHOT = 1
};

enum class ManifestPublishOutcome : uint32_t {
    UNKNOWN = 0,
    PENDING = 1,
    PUBLISHED = 2,
    REJECTED = 3,
    FAILED = 4
};

struct alignas(8) ManifestGenerationId {
    uint64_t generation;
    uint64_t parent_generation;
};

struct alignas(8) PublishedExtentRecord {
    uint64_t extent_id;
    ManifestGenerationId generation;
    uint64_t logical_offset;
    uint64_t logical_length;
    uint64_t storage_offset;
    uint64_t storage_length;
};

struct alignas(8) ManifestPublishIntent {
    ManifestGenerationId generation;
    uint64_t staged_extent_count;
    uint64_t staged_bytes_reserved;
    ManifestCutoverMode cutover_mode;
    uint32_t file_meta_offset;
    uint32_t barrier_request_seq;
    uint32_t reserved0;
};

struct alignas(8) ManifestPublishResult {
    ManifestGenerationId generation;
    uint64_t published_extent_count;
    uint64_t visible_bytes;
    ManifestPublishOutcome outcome;
    int32_t publish_errno;
    uint32_t barrier_ack_seq;
    uint32_t reserved0;
};

struct alignas(8) ManifestBarrierBookkeeping {
    uint32_t request_seq;
    uint32_t ack_seq;
    int32_t ack_errno;
    uint32_t reader_pins_observed;
    uint64_t requested_generation;
    uint64_t acked_generation;
};

struct alignas(8) ManifestReaderPinAccounting {
    uint64_t visible_generation;
    uint64_t oldest_reader_generation;
    uint32_t pinned_reader_count;
    uint32_t pinned_extent_count;
    uint64_t pinned_bytes;
};

struct alignas(8) ManifestStageBudgetReservation {
    uint64_t reserved_bytes;
    uint64_t validated_bytes;
    uint32_t reserved_extent_count;
    uint32_t staged_extent_count;
    uint32_t retired_extent_count;
    uint32_t reclaimable_extent_count;
};

static_assert(sizeof(ManifestGenerationId) == 16, "ManifestGenerationId must stay 16 bytes");
static_assert(sizeof(PublishedExtentRecord) == 56, "PublishedExtentRecord must stay 56 bytes");
static_assert(sizeof(ManifestPublishIntent) == 48, "ManifestPublishIntent must stay 48 bytes");
static_assert(sizeof(ManifestPublishResult) == 48, "ManifestPublishResult must stay 48 bytes");
static_assert(sizeof(ManifestBarrierBookkeeping) == 32, "ManifestBarrierBookkeeping must stay 32 bytes");
static_assert(sizeof(ManifestReaderPinAccounting) == 32, "ManifestReaderPinAccounting must stay 32 bytes");
static_assert(sizeof(ManifestStageBudgetReservation) == 32, "ManifestStageBudgetReservation must stay 32 bytes");

struct alignas(8) PressureAuthorityState {
    std::atomic<uint32_t> transition_seq;
    std::atomic<PressureAuthorityOwner> owner;
    std::atomic<PressureAuthorityPhase> phase;
    std::atomic<PressureAuthorityTerminalOutcome> terminal_outcome;
    std::atomic<uint64_t> episode_id;
    std::atomic<uint64_t> lease_deadline_ns;
    std::atomic<int32_t> terminal_errno;
    std::atomic<int32_t> original_failure_errno;
    std::atomic<uint32_t> original_failure_class;
    uint32_t reserved0;
    std::atomic<uint64_t> original_failure_signature;
};

static_assert(sizeof(PressureAuthorityState) == 56, "PressureAuthorityState must stay 56 bytes");

// 这是一个简单的定长结构，用于在共享内存中记录“在这个池子里打开过哪些文件”
struct alignas(TACHYON_CACHE_LINE_SIZE) FileMeta {
    uint32_t id;             // 文件唯一ID (可以用 slot index)
    uint32_t first_page_offset; // 文件内容的第一页
    uint32_t last_page_offset;  // 文件的最后一页 (方便追加写入)
    uint64_t file_size;      // 逻辑文件大小
    char filename[256];      // 文件名 (定长，简化设计)
    bool is_valid;           // 该槽位是否有效

    // SPEAR 线性步长预测元数据
    uint32_t last_page_idx;      // 上一次请求的页索引
    int32_t last_stride;         // 上一次检测到的步长
    uint32_t stride_confidence;  // 连续重复步长的置信度计数

    // 同步屏障序列 (用于 fsync/fclose ACK)
    std::atomic<uint32_t> sync_request_seq;
    std::atomic<uint32_t> sync_ack_seq;
    std::atomic<int32_t> sync_ack_errno;
    std::atomic<uint64_t> sync_requested_generation;
    std::atomic<uint64_t> sync_acked_generation;

    // 文件级显式远端欠账状态
    // local_visible_generation: 最近一次已在本地 publish 并对读取可见的 generation
    // remote_committed_generation: 最近一次已完成远端提交/清账的 generation
    // remote_closeout_reserved_generation: 后台 REMOTE_CLOSEOUT 已领取但尚未清账的 generation
    std::atomic<uint64_t> local_visible_generation;
    std::atomic<uint64_t> remote_committed_generation;
    std::atomic<uint64_t> remote_closeout_reserved_generation;

    // 文件级 CRC32 元数据 (E4)
    // 注意：file_crc32_file_size 仅表达 CRC32 快照对应的逻辑文件大小，不再承载远端提交语义。
    // state: 0=UNKNOWN, 1=VALID
    std::atomic<uint32_t> file_crc32;
    std::atomic<uint64_t> file_crc32_file_size;
    std::atomic<uint32_t> file_crc32_state;
};

inline void reset_file_remote_debt_state(FileMeta* meta) {
    if (!meta) {
        return;
    }
    meta->local_visible_generation.store(0, std::memory_order_relaxed);
    meta->remote_committed_generation.store(0, std::memory_order_relaxed);
    meta->remote_closeout_reserved_generation.store(0, std::memory_order_relaxed);
}

// 1. 内存页描述符 (Page Descriptor)
// 注意：现在这是一个定长的小结构体，大约几十字节
struct alignas(TACHYON_CACHE_LINE_SIZE) Page {
    uint32_t next_offset;    // 链表下一页
    uint32_t data_offset;    // 【新增】指向实际数据区的偏移量
    
    uint32_t data_len;       // 有效数据长度
    // 每次写入都递增；前端可恢复前，写入还不属于远端提交债务。
    std::atomic<uint32_t> write_epoch;
    // 已经成功落到本地可恢复存储的最新写入版本
    std::atomic<uint32_t> local_durable_epoch;
    // 页内尚未落入本地可恢复存储的字节范围 [start, end)；空范围表示回退到整页 epoch 判定。
    std::atomic<uint32_t> local_durable_dirty_start;
    std::atomic<uint32_t> local_durable_dirty_end;
    // 对大页使用细粒度 bitmap 记录稀疏脏块，避免小随机写把整个 min/max 区间都落入本地 durable。
    std::atomic<uint64_t> local_durable_dirty_chunks[TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS];
    // 已经成功提交到 S3 的最新写入版本
    std::atomic<uint32_t> committed_epoch;

    // 状态位 (0: FREE, 1: ALLOCATED, 2: FETCHING, 3: READY)
    std::atomic<PageState> state; 

    // 活跃 I/O 引用计数 (Shim 读写期间 pin，Worker 回收时必须为 0)
    std::atomic<uint32_t> pin_count;

    // 文件逻辑偏移量 (用于 S3 Range Get)
    uint64_t file_offset;

    uint8_t _padding[16];
    
    // // 填充对齐 (保持 32 或 64 字节对齐)
    // uint8_t _padding[48]; 
};

// 编译期断言，防止意外修改导致布局破坏
static_assert(sizeof(Page) == TACHYON_CACHE_LINE_SIZE, "Page descriptor size must stay one cache line");
static_assert(sizeof(std::atomic<PageState>) == 4, "Atomic PageState must be 4 bytes");

inline uint32_t tachyon_local_durable_dirty_chunk_count(uint64_t page_size) {
    if (page_size <= TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES) {
        return 0;
    }
    const uint64_t chunks =
        (page_size + TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES - 1) /
        TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES;
    if (chunks == 0 || chunks > TACHYON_LOCAL_DURABLE_DIRTY_MAX_CHUNKS) {
        return 0;
    }
    return static_cast<uint32_t>(chunks);
}

inline uint64_t tachyon_local_durable_dirty_chunk_word_mask(uint32_t start,
                                                            uint32_t end,
                                                            uint64_t page_size,
                                                            uint32_t word_index) {
    if (end <= start || start >= page_size) {
        return 0;
    }
    const uint32_t chunk_count = tachyon_local_durable_dirty_chunk_count(page_size);
    if (chunk_count == 0) {
        return 0;
    }
    const uint64_t clamped_end = std::min<uint64_t>(end, page_size);
    if (clamped_end <= start) {
        return 0;
    }
    uint32_t first = start / TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES;
    uint32_t last = static_cast<uint32_t>((clamped_end - 1) / TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES);
    if (first >= chunk_count) {
        return 0;
    }
    if (last >= chunk_count) {
        last = chunk_count - 1;
    }
    const uint32_t word_first = word_index * 64;
    const uint32_t word_last = word_first + 63;
    if (last < word_first || first > word_last) {
        return 0;
    }
    first = std::max<uint32_t>(first, word_first);
    last = std::min<uint32_t>(last, word_last);
    const uint32_t bit_start = first - word_first;
    const uint32_t bit_count = last - first + 1;
    const uint64_t bits =
        (bit_count >= 64) ? UINT64_MAX : ((1ULL << bit_count) - 1ULL);
    return bits << bit_start;
}

inline uint64_t tachyon_local_durable_dirty_chunk_mask(uint32_t start,
                                                       uint32_t end,
                                                       uint64_t page_size) {
    return tachyon_local_durable_dirty_chunk_word_mask(start, end, page_size, 0);
}

inline void tachyon_clear_local_durable_dirty_chunks(
    Page* page,
    std::memory_order order = std::memory_order_relaxed) {
    if (!page) {
        return;
    }
    for (uint32_t word = 0; word < TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS; ++word) {
        page->local_durable_dirty_chunks[word].store(0, order);
    }
}

inline bool tachyon_has_local_durable_dirty_chunks(
    const Page* page,
    std::memory_order order = std::memory_order_acquire) {
    if (!page) {
        return false;
    }
    for (uint32_t word = 0; word < TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS; ++word) {
        if (page->local_durable_dirty_chunks[word].load(order) != 0) {
            return true;
        }
    }
    return false;
}

inline void tachyon_merge_local_durable_dirty_chunks(Page* page,
                                                     uint32_t start,
                                                     uint32_t end,
                                                     uint64_t page_size) {
    if (!page) {
        return;
    }
    for (uint32_t word = 0; word < TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS; ++word) {
        const uint64_t mask =
            tachyon_local_durable_dirty_chunk_word_mask(start, end, page_size, word);
        if (mask != 0) {
            page->local_durable_dirty_chunks[word].fetch_or(mask, std::memory_order_acq_rel);
        }
    }
}

// 2. 超级块 (SuperBlock)
struct alignas(TACHYON_CACHE_LINE_SIZE) SuperBlock {
    uint32_t magic;
    uint32_t version;
    
    uint32_t page_size;
    uint32_t pool_size;
    
    uint32_t free_list_head;
    uint32_t dirty_list_head;
    
    uint32_t total_pages;
    uint32_t used_pages;

    SpinLock allocator_lock;

    uint32_t meta_area_offset; 
    uint32_t max_files;        // 支持的最大并发文件数 (例如 1024)

    uint32_t file_free_head;

    // 元数据状态 (用于协调格式化、同步等阶段)
    std::atomic<SharedMemoryState> state;

    // 错误信道 (存储 TachyonError 的值)
    std::atomic<uint32_t> last_error;     

    // 会话世代 (Epoch)
    std::atomic<uint64_t> session_id;     

    // 哈希索引区偏移量 (为 O(1) 查找预留)
    uint32_t file_index_offset; 
    uint32_t file_index_capacity;

    // Per-file RW 锁表元信息（E1 基础设施）
    uint32_t per_file_lock_area_offset;
    uint32_t per_file_lock_area_capacity;
    std::atomic<uint32_t> per_file_locking_enabled;

    // 背压元数据 (F1: 只做观测与状态表达，不改变写入语义)
    std::atomic<uint32_t> backpressure_high_watermark_pages;
    std::atomic<uint32_t> backpressure_low_watermark_pages;
    std::atomic<BackpressureGateState> backpressure_gate_state;
    std::atomic<uint32_t> backpressure_wakeup_seq;
    PressureAuthorityState pressure_authority;

    // SHM owner 元数据（用于保守接管判定与排障）
    std::atomic<uint32_t> owner_pid;
    uint32_t owner_metadata_reserved;
    std::atomic<uint64_t> owner_start_time_ticks;
    std::atomic<uint64_t> owner_heartbeat_ns;

    ManifestRingBuffer<4096> ring_buffer;
    
    // uint8_t _padding[84];
};

static_assert(sizeof(SuperBlock) % TACHYON_CACHE_LINE_SIZE == 0, "SuperBlock descriptor size must be 128 bytes");
static_assert(sizeof(std::atomic<SharedMemoryState>) == 4, "Atomic SharedMemoryState must be 4 bytes");
static_assert(sizeof(std::atomic<BackpressureGateState>) == 4, "Atomic BackpressureGateState must be 4 bytes");
static_assert(sizeof(std::atomic<PressureAuthorityOwner>) == 4, "Atomic PressureAuthorityOwner must be 4 bytes");
static_assert(sizeof(std::atomic<PressureAuthorityPhase>) == 4, "Atomic PressureAuthorityPhase must be 4 bytes");
static_assert(sizeof(std::atomic<PressureAuthorityTerminalOutcome>) == 4, "Atomic PressureAuthorityTerminalOutcome must be 4 bytes");
static_assert(sizeof(std::atomic<ManifestCutoverMode>) == 4, "Atomic ManifestCutoverMode must be 4 bytes");
static_assert(sizeof(std::atomic<ManifestPublishOutcome>) == 4, "Atomic ManifestPublishOutcome must be 4 bytes");
static_assert(sizeof(std::atomic<uint32_t>) == 4, "Atomic uint32_t must be 4 bytes");
static_assert(sizeof(std::atomic<uint64_t>) == 8, "Atomic uint64_t must be 8 bytes");
