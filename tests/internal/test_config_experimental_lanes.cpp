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

int run_reload_child(const char* frontend_managed,
                     const char* writeback_mode,
                     const char* confirmation_mode,
                     const char* stage_root,
                     bool expect_override_values) {
    const pid_t pid = fork();
    if (pid < 0) {
        return -1;
    }
    if (pid == 0) {
        setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
        unsetenv("S3_ENDPOINT");
        unsetenv("S3_ACCESS_KEY");
        unsetenv("S3_SECRET_KEY");

        set_or_unset_env("TACHYON_EXPERIMENT_FRONTEND_MANAGED", frontend_managed);
        set_or_unset_env("TACHYON_EXPERIMENT_WRITEBACK_MODE", writeback_mode);
        set_or_unset_env("TACHYON_EXPERIMENT_CONFIRMATION_MODE", confirmation_mode);
        set_or_unset_env("TACHYON_EXPERIMENT_FRONTEND_STAGE_ROOT", stage_root);

        TachyonConfig::Reload();
        const auto& config = TachyonConfig::Get();

        if (!expect_override_values) {
            const bool default_ok =
                config.experiment.frontend_managed == ExperimentalFrontendManagedMode::ON &&
                config.experiment.writeback_mode == ExperimentalWritebackMode::ASYNC &&
                config.experiment.confirmation_mode ==
                    ExperimentalConfirmationMode::STRICT_PUBLISH_ACK &&
                config.experiment.frontend_stage_root.empty();
            _exit(default_ok ? 0 : 11);
        }

        const bool override_ok =
            config.experiment.frontend_managed == ExperimentalFrontendManagedMode::OFF &&
            config.experiment.writeback_mode == ExperimentalWritebackMode::SYNC_PERSIST &&
            config.experiment.confirmation_mode ==
                ExperimentalConfirmationMode::UPLOAD_DONE_ACK &&
            config.experiment.frontend_stage_root == "/tmp/tachyon-experiment-stage";
        _exit(override_ok ? 0 : 12);
    }

    int status = 0;
    if (waitpid(pid, &status, 0) != pid) {
        return -1;
    }
    return status;
}

}  // namespace

int main() {
    const int default_status = run_reload_child(nullptr, nullptr, nullptr, nullptr, false);
    assert(default_status >= 0);
    assert(WIFEXITED(default_status));
    assert(WEXITSTATUS(default_status) == 0);

    const int override_status = run_reload_child(
        "off",
        "sync_persist",
        "upload_done_ack",
        "/tmp/tachyon-experiment-stage",
        true);
    assert(override_status >= 0);
    assert(WIFEXITED(override_status));
    assert(WEXITSTATUS(override_status) == 0);

    const int invalid_status = run_reload_child("bad_mode", nullptr, nullptr, nullptr, false);
    assert(invalid_status >= 0);
    assert(WIFSIGNALED(invalid_status));
    assert(WTERMSIG(invalid_status) == SIGABRT);

    std::cout << ">>> CONFIG EXPERIMENTAL LANE TESTS PASSED <<<" << std::endl;
    return 0;
}
