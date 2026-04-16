#include "core/frontend_stage_path.hpp"

#include <system_error>

namespace {

bool is_relative_component_safe(const std::filesystem::path& component) {
    const std::string token = component.generic_string();
    return !token.empty() && token != "." && token != "..";
}

}  // namespace

bool resolve_frontend_stage_path(const TachyonConfig& config,
                                 const char* tachyon_path,
                                 std::filesystem::path* out_path,
                                 std::string* out_error) {
    if (!out_path) {
        if (out_error) {
            *out_error = "output path pointer is null";
        }
        return false;
    }

    if (!tachyon_path || tachyon_path[0] == '\0') {
        if (out_error) {
            *out_error = "tachyon path is empty";
        }
        return false;
    }

    if (!experimental_frontend_managed_off(config)) {
        if (out_error) {
            *out_error = "frontend managed off experiment is not enabled";
        }
        return false;
    }

    if (config.experiment.frontend_stage_root.empty()) {
        if (out_error) {
            *out_error = "frontend stage root is empty";
        }
        return false;
    }

    const std::string path_text(tachyon_path);
    const std::string& prefix = config.intercept_prefix;
    if (path_text.rfind(prefix, 0) != 0) {
        if (out_error) {
            *out_error = "tachyon path does not match intercept prefix";
        }
        return false;
    }

    const std::string relative_text = path_text.substr(prefix.size());
    if (relative_text.empty()) {
        if (out_error) {
            *out_error = "relative frontend stage path is empty";
        }
        return false;
    }

    std::filesystem::path resolved = std::filesystem::path(config.experiment.frontend_stage_root);
    for (const auto& component : std::filesystem::path(relative_text)) {
        if (!is_relative_component_safe(component)) {
            if (out_error) {
                *out_error = "frontend stage path contains unsafe component";
            }
            return false;
        }
        resolved /= component;
    }

    *out_path = resolved;
    return true;
}

bool ensure_frontend_stage_parent_dir(const std::filesystem::path& path,
                                      std::string* out_error) {
    const std::filesystem::path parent = path.parent_path();
    if (parent.empty()) {
        return true;
    }

    std::error_code ec;
    std::filesystem::create_directories(parent, ec);
    if (ec) {
        if (out_error) {
            *out_error = ec.message();
        }
        return false;
    }
    return true;
}
