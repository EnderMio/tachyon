#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "core/local_wal.hpp"

namespace {

std::filesystem::path make_unique_wal_path(const char* case_name) {
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return std::filesystem::path("/var/tmp") /
           (std::string("tachyon_local_wal_") + case_name + "_" + std::to_string(pid) + "_" +
            std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

bool case_committed_transaction_survives_reload() {
    const auto wal_path = make_unique_wal_path("committed_reload");
    cleanup_file(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = 7;
    request.tx_id = 11;
    request.visible_file_size = 5;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 3,
        .data = {'H', 'E', 'L', 'L', 'O'},
    });

    const bool append_ok =
        tachyon::core::local_wal::append_transaction(wal_path, request, &error);
    if (!append_ok) {
        cleanup_file(wal_path);
        return false;
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return load.status == tachyon::core::local_wal::LoadStatus::OK &&
           state.transactions.size() == 1 &&
           state.transactions[0].file_id == 7 &&
           state.transactions[0].tx_id == 11 &&
           state.transactions[0].writes.size() == 1 &&
           std::string(state.transactions[0].writes[0].data.begin(),
                       state.transactions[0].writes[0].data.end()) == "HELLO";
}

bool case_torn_tail_is_ignored() {
    const auto wal_path = make_unique_wal_path("torn_tail");
    cleanup_file(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = 3;
    request.tx_id = 9;
    request.visible_file_size = 4;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 1,
        .data = {'D', 'A', 'T', 'A'},
    });

    if (!tachyon::core::local_wal::append_transaction(wal_path, request, &error)) {
        cleanup_file(wal_path);
        return false;
    }

    {
        std::ofstream tail(wal_path, std::ios::binary | std::ios::app);
        const char bytes[5] = {'T', 'A', 'I', 'L', '!'};
        tail.write(bytes, sizeof(bytes));
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return load.status == tachyon::core::local_wal::LoadStatus::OK &&
           load.ignored_torn_tail &&
           state.transactions.size() == 1;
}

}  // namespace

int main() {
    if (!case_committed_transaction_survives_reload()) {
        std::cerr << "[FAIL] committed local WAL transaction was not replayed." << std::endl;
        return 1;
    }
    if (!case_torn_tail_is_ignored()) {
        std::cerr << "[FAIL] local WAL torn tail handling regressed." << std::endl;
        return 1;
    }

    std::cout << "[PASS] local WAL persists committed transactions and ignores torn tails." << std::endl;
    return 0;
}
