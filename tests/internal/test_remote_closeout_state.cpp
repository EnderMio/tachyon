#include <atomic>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <string>
#include <system_error>

#include <unistd.h>

#include "core/layout.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/remote_closeout.hpp"

namespace {

using tachyon::worker::ImmutableExtentCatalog;
using namespace tachyon::worker::manifest_journal;

std::filesystem::path make_unique_catalog_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_remote_closeout_state_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
    std::filesystem::remove(std::filesystem::path(path.string() + ".payload"), ec);
}

bool stage_literal(ImmutableExtentCatalog& catalog,
                   uint32_t meta_offset,
                   uint64_t logical_offset,
                   const std::string& payload,
                   uint64_t* out_extent_id) {
    std::string error;
    return catalog.stage_extent(
        meta_offset,
        logical_offset,
        logical_offset,
        payload.data(),
        payload.size(),
        out_extent_id,
        &error);
}

bool publish_literal(ManifestPublicationState& publication,
                     ImmutableExtentCatalog& catalog,
                     uint32_t meta_offset,
                     uint64_t generation,
                     uint64_t parent_generation,
                     const std::string& payload) {
    uint64_t extent_id = 0;
    if (!stage_literal(catalog, meta_offset, 0, payload, &extent_id)) {
        return false;
    }

    std::string error;
    return publication.publish(
        meta_offset,
        ManifestGenerationId{generation, parent_generation},
        payload.size(),
        ManifestStageBudgetReservation{
            payload.size(),
            payload.size(),
            1,
            1,
            static_cast<uint32_t>(publication.visible_head().visible_extents.size()),
            static_cast<uint32_t>(publication.visible_head().visible_extents.size()),
        },
        &error);
}

struct ScopedPublicationRuntime {
    explicit ScopedPublicationRuntime(const char* case_name)
        : journal_path(make_unique_catalog_journal_path(case_name)),
          catalog(journal_path) {
        cleanup_file(journal_path);
        registry.journal_path = journal_path;
        registry.catalog = &catalog;
        old_catalog = g_immutable_extent_catalog.exchange(&catalog, std::memory_order_acq_rel);
        old_registry =
            g_manifest_publication_registry.exchange(&registry, std::memory_order_acq_rel);
    }

    ~ScopedPublicationRuntime() {
        g_manifest_publication_registry.store(old_registry, std::memory_order_release);
        g_immutable_extent_catalog.store(old_catalog, std::memory_order_release);
        cleanup_file(journal_path);
    }

    std::filesystem::path journal_path;
    ImmutableExtentCatalog catalog;
    ManifestPublicationRegistry registry{};
    ImmutableExtentCatalog* old_catalog = nullptr;
    ManifestPublicationRegistry* old_registry = nullptr;
};

bool case_claimed_closeout_generation_is_stable_across_later_publish() {
    ScopedPublicationRuntime runtime("claim_snapshot");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 71);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 71, 1, 0, "OLD!");
    meta.local_visible_generation.store(1, std::memory_order_release);

    RemoteCloseoutClaim claim{};
    std::string error;
    ok = ok && claim_remote_closeout_generation(71, &meta, &claim, &error);
    ok = ok && claim.generation == 1;
    ok = ok && claim.visible_head.has_visible_generation;
    ok = ok && claim.visible_head.generation.generation == 1;
    ok = ok && claim.visible_head.visible_extents.size() == 1;
    ok = ok && publication != nullptr &&
         publish_literal(*publication, runtime.catalog, 71, 2, 1, "NEW!");
    meta.local_visible_generation.store(2, std::memory_order_release);
    ok = ok && claim.visible_head.generation.generation == 1;
    ok = ok && claim.visible_head.visible_extents.size() == 1;
    ok = ok && claim.visible_head.visible_extents[0].extent.generation.generation == 1;
    ok = ok && meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 1;

    ManifestVisibleHead retained_claimed_generation{};
    ok = ok && publication->copy_visible_generation(1, &retained_claimed_generation, &error);
    ok = ok && retained_claimed_generation.has_visible_generation;
    ok = ok && retained_claimed_generation.generation.generation == 1;
    ok = ok && retained_claimed_generation.visible_extents.size() == 1;
    ok = ok && retained_claimed_generation.visible_extents[0].extent.generation.generation == 1;

    ok = ok && complete_remote_closeout_generation(71, &meta, 1, true);
    ManifestVisibleHead released_claimed_generation{};
    const bool released_generation_found =
        publication->copy_visible_generation(1, &released_claimed_generation, &error);
    ok = ok && !released_generation_found;
    ok = ok && publication->retained_visible_generation_count() == 1;
    ok = ok && meta.remote_committed_generation.load(std::memory_order_acquire) == 1;
    ok = ok && meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0;
    return ok;
}

bool case_closeout_success_advances_only_claimed_generation() {
    FileMeta meta{};
    meta.local_visible_generation.store(5, std::memory_order_release);
    meta.remote_committed_generation.store(2, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(5, std::memory_order_release);

    const bool ok =
        complete_remote_closeout_generation(&meta, 5, true) &&
        meta.remote_committed_generation.load(std::memory_order_acquire) == 5 &&
        meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0;
    return ok;
}

bool case_duplicate_or_older_closeout_does_not_regress_state() {
    FileMeta meta{};
    meta.local_visible_generation.store(6, std::memory_order_release);
    meta.remote_committed_generation.store(6, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);

    const bool duplicate_ok = complete_remote_closeout_generation(&meta, 6, true);
    const bool older_ok = complete_remote_closeout_generation(&meta, 5, true);
    const bool failed_unclaimed_ok = !complete_remote_closeout_generation(&meta, 7, false);

    BackgroundTaskPool pool(1, [](const WorkerTask&) {});
    WorkerTask first{};
    first.kind = WorkerTaskKind::REMOTE_CLOSEOUT;
    first.meta_offset = 77;
    first.page_offset = 77;
    first.generation = 8;

    WorkerTask duplicate = first;
    WorkerTask newer = first;
    newer.generation = 9;

    const WorkerTaskSubmitResult first_submit = pool.submit(first);
    const WorkerTaskSubmitResult duplicate_submit = pool.submit(duplicate);
    const WorkerTaskSubmitResult newer_submit = pool.submit(newer);
    pool.wait_for_file(77);

    return duplicate_ok &&
           older_ok &&
           failed_unclaimed_ok &&
           meta.remote_committed_generation.load(std::memory_order_acquire) == 6 &&
           meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0 &&
           first_submit == WorkerTaskSubmitResult::ACCEPTED &&
           duplicate_submit == WorkerTaskSubmitResult::DUPLICATE &&
           newer_submit == WorkerTaskSubmitResult::ACCEPTED;
}

bool case_remote_closeout_dedupe_key_keeps_full_generation_bits() {
    BackgroundTaskPool pool(1, [](const WorkerTask&) {});

    WorkerTask first{};
    first.kind = WorkerTaskKind::REMOTE_CLOSEOUT;
    first.page_offset = 123;
    first.meta_offset = 123;
    first.generation = 1;

    WorkerTask high_bits = first;
    high_bits.generation = (1ULL << 40) + 1ULL;

    const WorkerTaskSubmitResult first_submit = pool.submit(first);
    const WorkerTaskSubmitResult high_bits_submit = pool.submit(high_bits);
    pool.wait_for_file(123);
    return first_submit == WorkerTaskSubmitResult::ACCEPTED &&
           high_bits_submit == WorkerTaskSubmitResult::ACCEPTED;
}

bool case_capture_foreground_visible_checkpoint_reads_local_tip() {
    FileMeta meta{};
    meta.local_visible_generation.store(9, std::memory_order_release);
    meta.remote_committed_generation.store(4, std::memory_order_release);

    const auto checkpoint = capture_foreground_visible_generation_checkpoint(&meta);
    return checkpoint.generation == 9 &&
           !has_remote_object_store_completion_reached_checkpoint(&meta, checkpoint);
}

bool case_remote_object_store_completion_check_honors_target_generation() {
    FileMeta meta{};
    meta.local_visible_generation.store(12, std::memory_order_release);
    meta.remote_committed_generation.store(7, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(12, std::memory_order_release);

    return has_remote_object_store_completion_reached_generation(&meta, 7) &&
           !has_remote_object_store_completion_reached_generation(&meta, 8) &&
           !has_remote_object_store_completion_reached_checkpoint(
               &meta,
               ForegroundVisibleGenerationCheckpoint{12});
}

bool case_best_effort_enqueue_claims_latest_visible_generation() {
    ScopedPublicationRuntime runtime("best_effort_enqueue");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    std::snprintf(meta.filename, sizeof(meta.filename), "%s", "/tachyon/best_effort_remote_closeout.dat");

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 88);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 88, 3, 0, "PAYLOAD");
    meta.local_visible_generation.store(3, std::memory_order_release);

    std::atomic<uint64_t> observed_generation{0};
    BackgroundTaskPool pool(1, [&](const WorkerTask& task) {
        observed_generation.store(task.generation, std::memory_order_release);
    });

    ok = ok && enqueue_remote_closeout_best_effort(pool, 88, &meta, "TEST_REMOTE_CLOSEOUT");
    pool.wait_for_file(88);

    ok = ok &&
         observed_generation.load(std::memory_order_acquire) == 3 &&
         meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 3;
    return ok;
}

bool case_best_effort_enqueue_is_idempotent_when_generation_already_reserved() {
    ScopedPublicationRuntime runtime("best_effort_idempotent_reserved");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    std::snprintf(
        meta.filename,
        sizeof(meta.filename),
        "%s",
        "/tachyon/best_effort_remote_closeout_reserved.dat");

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 93);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 93, 6, 0, "TIP006");
    meta.local_visible_generation.store(6, std::memory_order_release);
    if (!ok) {
        return false;
    }

    std::atomic<uint64_t> handled_count{0};
    BackgroundTaskPool pool(1, [&](const WorkerTask&) {
        handled_count.fetch_add(1, std::memory_order_acq_rel);
    });

    ok = enqueue_remote_closeout_best_effort(pool, 93, &meta, "TEST_REMOTE_CLOSEOUT_FIRST");
    ok = ok && !enqueue_remote_closeout_best_effort(pool, 93, &meta, "TEST_REMOTE_CLOSEOUT_DUP");
    pool.wait_for_file(93);

    return ok &&
           handled_count.load(std::memory_order_acquire) == 1 &&
           meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 6;
}

bool case_failed_enqueue_rolls_back_reserved_generation() {
    ScopedPublicationRuntime runtime("enqueue_failure_rollback");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    std::snprintf(meta.filename, sizeof(meta.filename), "%s", "/tachyon/enqueue_failure_rollback.dat");

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 89);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 89, 4, 0, "FAILQ");
    meta.local_visible_generation.store(4, std::memory_order_release);
    if (!ok) {
        return false;
    }

    BackgroundTaskPool pool(1, [](const WorkerTask&) {});
    pool.stop();

    std::string error;
    const bool enqueued = enqueue_remote_closeout_best_effort(
        pool,
        89,
        &meta,
        "TEST_ENQUEUE_FAILURE");
    const bool drained = drain_remote_object_store_completion_to_generation(
        pool,
        89,
        &meta,
        4,
        "TEST_DRAIN_FAILURE",
        &error);

    return !enqueued &&
           !drained &&
           error == "failed to enqueue remote closeout drain" &&
           meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0 &&
           meta.remote_committed_generation.load(std::memory_order_acquire) == 0;
}

bool case_drain_remote_object_store_completion_to_generation_waits_for_target() {
    ScopedPublicationRuntime runtime("drain_to_generation");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    std::snprintf(meta.filename, sizeof(meta.filename), "%s", "/tachyon/drain_to_generation.dat");

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 91);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 91, 5, 0, "TAIL5");
    meta.local_visible_generation.store(5, std::memory_order_release);
    if (!ok) {
        return false;
    }

    std::atomic<uint64_t> completed_generation{0};
    BackgroundTaskPool pool(1, [&](const WorkerTask& task) {
        completed_generation.store(task.generation, std::memory_order_release);
        (void)complete_remote_closeout_generation(&meta, task.generation, true);
    });

    std::string error;
    ok = drain_remote_object_store_completion_to_generation(
        pool,
        91,
        &meta,
        5,
        "TEST_DRAIN_TARGET",
        &error);
    pool.wait_for_file(91);

    return ok &&
           error.empty() &&
           completed_generation.load(std::memory_order_acquire) == 5 &&
           has_remote_object_store_completion_reached_generation(&meta, 5) &&
           meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0;
}

bool case_drain_remote_object_store_completion_to_current_tip_captures_starting_tip() {
    ScopedPublicationRuntime runtime("drain_to_tip");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    std::snprintf(meta.filename, sizeof(meta.filename), "%s", "/tachyon/drain_to_tip.dat");

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 92);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 92, 3, 0, "TIP3");
    meta.local_visible_generation.store(3, std::memory_order_release);
    if (!ok) {
        return false;
    }

    std::atomic<int> handled_tasks{0};
    BackgroundTaskPool pool(1, [&](const WorkerTask& task) {
        handled_tasks.fetch_add(1, std::memory_order_acq_rel);
        if (task.generation == 3) {
            (void)publish_literal(*publication, runtime.catalog, 92, 4, 3, "TIP4");
            meta.local_visible_generation.store(4, std::memory_order_release);
        }
        (void)complete_remote_closeout_generation(&meta, task.generation, true);
    });

    ForegroundVisibleGenerationCheckpoint checkpoint{};
    std::string error;
    ok = drain_remote_object_store_completion_to_current_tip(
        pool,
        92,
        &meta,
        "TEST_DRAIN_TIP",
        &checkpoint,
        &error);
    pool.wait_for_file(92);

    return ok &&
           error.empty() &&
           checkpoint.generation == 3 &&
           handled_tasks.load(std::memory_order_acquire) == 1 &&
           meta.remote_committed_generation.load(std::memory_order_acquire) == 3 &&
           meta.local_visible_generation.load(std::memory_order_acquire) == 4 &&
           !has_remote_object_store_completion_reached_generation(&meta, 4);
}

bool case_stale_closeout_snapshot_failure_requeues_latest_generation() {
    ScopedPublicationRuntime runtime("stale_snapshot_requeue");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    std::snprintf(meta.filename, sizeof(meta.filename), "%s", "/tachyon/stale_snapshot_requeue.dat");

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 94);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 94, 1, 0, "GEN001");
    meta.local_visible_generation.store(1, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(1, std::memory_order_release);

    ok = ok && publication != nullptr &&
         publish_literal(*publication, runtime.catalog, 94, 2, 1, "GEN002");
    meta.local_visible_generation.store(2, std::memory_order_release);
    if (!ok) {
        return false;
    }

    ManifestVisibleHead old_generation{};
    std::string snapshot_error;
    const bool old_snapshot_found =
        publication->copy_visible_generation(1, &old_generation, &snapshot_error);
    if (old_snapshot_found || publication->retained_visible_generation_count() != 1) {
        return false;
    }

    std::atomic<uint64_t> observed_generation{0};
    BackgroundTaskPool pool(1, [&](const WorkerTask& task) {
        observed_generation.store(task.generation, std::memory_order_release);
    });

    ok = complete_failed_remote_closeout_and_requeue_latest(
        pool,
        94,
        &meta,
        1,
        "TEST_STALE_SNAPSHOT");
    pool.wait_for_file(94);

    return ok &&
           observed_generation.load(std::memory_order_acquire) == 2 &&
           meta.remote_committed_generation.load(std::memory_order_acquire) == 0 &&
           meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 2;
}

bool case_current_closeout_failure_does_not_spin_requeue_same_generation() {
    ScopedPublicationRuntime runtime("current_failure_no_spin");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    std::snprintf(meta.filename, sizeof(meta.filename), "%s", "/tachyon/current_failure_no_spin.dat");

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 95);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 95, 3, 0, "GEN003");
    meta.local_visible_generation.store(3, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(3, std::memory_order_release);
    if (!ok) {
        return false;
    }

    std::atomic<uint64_t> observed_generation{0};
    BackgroundTaskPool pool(1, [&](const WorkerTask& task) {
        observed_generation.store(task.generation, std::memory_order_release);
    });

    ok = complete_failed_remote_closeout_and_requeue_latest(
        pool,
        95,
        &meta,
        3,
        "TEST_CURRENT_FAILURE");
    pool.wait_for_file(95);

    return ok &&
           observed_generation.load(std::memory_order_acquire) == 0 &&
           meta.remote_committed_generation.load(std::memory_order_acquire) == 0 &&
           meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0;
}

bool case_stale_claim_is_coalesced_to_latest_generation_before_upload() {
    ScopedPublicationRuntime runtime("stale_claim_coalesce_latest");

    FileMeta meta{};
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    std::snprintf(meta.filename, sizeof(meta.filename), "%s", "/tachyon/stale_claim_coalesce.dat");

    auto* publication = ensure_manifest_publication_state_locked(&runtime.registry, 96);
    bool ok = publication != nullptr &&
              publish_literal(*publication, runtime.catalog, 96, 1, 0, "GEN001");
    meta.local_visible_generation.store(1, std::memory_order_release);
    RemoteCloseoutClaim claim{};
    std::string error;
    ok = ok && claim_remote_closeout_generation(96, &meta, &claim, &error);
    ok = ok && claim.generation == 1;

    ok = ok && publication != nullptr &&
         publish_literal(*publication, runtime.catalog, 96, 2, 1, "GEN002");
    meta.local_visible_generation.store(2, std::memory_order_release);
    if (!ok) {
        return false;
    }

    std::atomic<uint64_t> observed_generation{0};
    BackgroundTaskPool pool(1, [&](const WorkerTask& task) {
        observed_generation.store(task.generation, std::memory_order_release);
    });

    const auto coalesce_result = coalesce_stale_remote_closeout_claim(
        pool,
        96,
        &meta,
        1,
        "TEST_STALE_CLAIM_COALESCE");
    pool.wait_for_file(96);

    ManifestVisibleHead old_generation{};
    ManifestVisibleHead latest_generation{};
    std::string snapshot_error;
    const bool old_snapshot_found =
        publication->copy_visible_generation(1, &old_generation, &snapshot_error);
    const bool latest_snapshot_found =
        publication->copy_visible_generation(2, &latest_generation, &snapshot_error);

    return coalesce_result == RemoteCloseoutCoalesceResult::COALESCED &&
           observed_generation.load(std::memory_order_acquire) == 2 &&
           meta.remote_committed_generation.load(std::memory_order_acquire) == 0 &&
           meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 2 &&
           !old_snapshot_found &&
           latest_snapshot_found;
}

}  // namespace

int main() {
    if (!case_claimed_closeout_generation_is_stable_across_later_publish()) {
        std::cerr << "[FAIL] remote closeout claim should hold a frozen visible generation view."
                  << std::endl;
        return 1;
    }
    if (!case_closeout_success_advances_only_claimed_generation()) {
        std::cerr << "[FAIL] remote closeout success should advance only the claimed generation."
                  << std::endl;
        return 1;
    }
    if (!case_duplicate_or_older_closeout_does_not_regress_state()) {
        std::cerr << "[FAIL] duplicate or older remote closeout attempts should not regress state."
                  << std::endl;
        return 1;
    }
    if (!case_remote_closeout_dedupe_key_keeps_full_generation_bits()) {
        std::cerr << "[FAIL] remote closeout dedupe key must keep full generation bits."
                  << std::endl;
        return 1;
    }
    if (!case_capture_foreground_visible_checkpoint_reads_local_tip()) {
        std::cerr << "[FAIL] foreground-visible checkpoint capture should snapshot the current local tip."
                  << std::endl;
        return 1;
    }
    if (!case_remote_object_store_completion_check_honors_target_generation()) {
        std::cerr << "[FAIL] remote object-store completion checks should compare against the requested target."
                  << std::endl;
        return 1;
    }
    if (!case_best_effort_enqueue_claims_latest_visible_generation()) {
        std::cerr << "[FAIL] best-effort remote closeout enqueue should claim and submit the latest visible generation."
                  << std::endl;
        return 1;
    }
    if (!case_best_effort_enqueue_is_idempotent_when_generation_already_reserved()) {
        std::cerr << "[FAIL] best-effort remote closeout enqueue should stay idempotent while a generation is already reserved."
                  << std::endl;
        return 1;
    }
    if (!case_failed_enqueue_rolls_back_reserved_generation()) {
        std::cerr << "[FAIL] failed remote closeout enqueue should roll back reservation and let drain fail fast."
                  << std::endl;
        return 1;
    }
    if (!case_drain_remote_object_store_completion_to_generation_waits_for_target()) {
        std::cerr << "[FAIL] drain-to-generation should wait until remote object-store completion reaches the target."
                  << std::endl;
        return 1;
    }
    if (!case_drain_remote_object_store_completion_to_current_tip_captures_starting_tip()) {
        std::cerr << "[FAIL] drain-to-current-tip should use the foreground-visible tip captured at call time."
                  << std::endl;
        return 1;
    }
    if (!case_stale_closeout_snapshot_failure_requeues_latest_generation()) {
        std::cerr << "[FAIL] stale remote closeout snapshot failures should requeue the latest generation."
                  << std::endl;
        return 1;
    }
    if (!case_current_closeout_failure_does_not_spin_requeue_same_generation()) {
        std::cerr << "[FAIL] current remote closeout failures should not spin-requeue the same generation."
                  << std::endl;
        return 1;
    }
    if (!case_stale_claim_is_coalesced_to_latest_generation_before_upload()) {
        std::cerr << "[FAIL] stale remote closeout claims should coalesce to the latest generation before upload."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] remote closeout reservation and completion state is generation-stable."
              << std::endl;
    return 0;
}
