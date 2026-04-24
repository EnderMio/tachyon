#include <cassert>
#include <csignal>
#include <cstdlib>
#include <iostream>
#include <string>
#include <sys/wait.h>
#include <unistd.h>

#include "core/config.hpp"

namespace {

void set_or_unset_env(const char* name, const char* value) {
    if (value == nullptr) {
        unsetenv(name);
    } else {
        setenv(name, value, 1);
    }
}

int run_reload_child(const char* writeback_mode,
                     const char* confirmation_mode,
                     bool expect_success) {
    const pid_t pid = fork();
    if (pid < 0) {
        return -1;
    }
    if (pid == 0) {
        setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
        unsetenv("S3_ENDPOINT");
        unsetenv("S3_ACCESS_KEY");
        unsetenv("S3_SECRET_KEY");

        set_or_unset_env("TACHYON_EXPERIMENT_WRITEBACK_MODE", writeback_mode);
        set_or_unset_env("TACHYON_EXPERIMENT_CONFIRMATION_MODE", confirmation_mode);

        TachyonConfig::Reload();
        (void)TachyonConfig::Get();
        _exit(expect_success ? 0 : 13);
    }

    int status = 0;
    if (waitpid(pid, &status, 0) != pid) {
        return -1;
    }
    return status;
}

}  // namespace

int main() {
    const int default_status = run_reload_child(nullptr, nullptr, true);
    if (!(default_status >= 0 && WIFEXITED(default_status) && WEXITSTATUS(default_status) == 0)) {
        std::cerr << "[FAIL] default config reload should succeed without deprecated experiment envs."
                  << std::endl;
        return 1;
    }

    const int deprecated_writeback_status = run_reload_child("sync_persist", nullptr, false);
    if (!(deprecated_writeback_status >= 0 &&
          WIFSIGNALED(deprecated_writeback_status) &&
          WTERMSIG(deprecated_writeback_status) == SIGABRT)) {
        std::cerr << "[FAIL] deprecated writeback experiment env must be rejected." << std::endl;
        return 1;
    }

    const int deprecated_confirmation_status = run_reload_child(nullptr, "upload_done_ack", false);
    if (!(deprecated_confirmation_status >= 0 &&
          WIFSIGNALED(deprecated_confirmation_status) &&
          WTERMSIG(deprecated_confirmation_status) == SIGABRT)) {
        std::cerr << "[FAIL] deprecated confirmation experiment env must be rejected." << std::endl;
        return 1;
    }

    const int deprecated_both_status = run_reload_child("sync_persist", "upload_done_ack", false);
    if (!(deprecated_both_status >= 0 &&
          WIFSIGNALED(deprecated_both_status) &&
          WTERMSIG(deprecated_both_status) == SIGABRT)) {
        std::cerr << "[FAIL] deprecated experiment env combination must be rejected." << std::endl;
        return 1;
    }

    const int invalid_status = run_reload_child("bad_mode", nullptr, false);
    if (!(invalid_status >= 0 &&
          WIFSIGNALED(invalid_status) &&
          WTERMSIG(invalid_status) == SIGABRT)) {
        std::cerr << "[FAIL] invalid experiment env must still be rejected." << std::endl;
        return 1;
    }

    std::cout << ">>> CONFIG EXPERIMENTAL LANE TESTS PASSED <<<" << std::endl;
    return 0;
}
