#include <cassert>
#include <csignal>
#include <iostream>
#include <string>
#include <sys/wait.h>
#include <unistd.h>

#include "core/config.hpp"

namespace {

int run_config_reload_child(const char* endpoint) {
    const pid_t pid = fork();
    if (pid < 0) {
        return -1;
    }
    if (pid == 0) {
        setenv("TACHYON_PERSISTENCE_MODE", "full", 1);
        setenv("S3_ENDPOINT", endpoint, 1);
        setenv("S3_ACCESS_KEY", "test", 1);
        setenv("S3_SECRET_KEY", "test", 1);
        setenv("S3_BUCKET", "tachyon-data", 1);
        setenv("S3_REGION", "us-east-1", 1);

        TachyonConfig::Reload();
        const auto& config = TachyonConfig::Get();
        if (std::string(endpoint) == "http://127.0.0.1:4566" && config.s3_endpoint != "127.0.0.1:4566") {
            _exit(3);
        }
        _exit(0);
    }

    int status = 0;
    if (waitpid(pid, &status, 0) != pid) {
        return -1;
    }
    return status;
}

}

int main() {
    const int legacy_status = run_config_reload_child("http://host.orb.internal:9000");
    assert(legacy_status >= 0);
    assert(WIFSIGNALED(legacy_status));
    assert(WTERMSIG(legacy_status) == SIGABRT);

    const int canonical_status = run_config_reload_child("http://127.0.0.1:4566");
    assert(canonical_status >= 0);
    assert(WIFEXITED(canonical_status));
    assert(WEXITSTATUS(canonical_status) == 0);

    std::cout << ">>> CONFIG S3 ENDPOINT GUARD TESTS PASSED <<<" << std::endl;
    return 0;
}
