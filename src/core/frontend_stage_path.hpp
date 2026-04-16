#pragma once

#include <filesystem>
#include <string>

#include "core/config.hpp"

bool resolve_frontend_stage_path(const TachyonConfig& config,
                                 const char* tachyon_path,
                                 std::filesystem::path* out_path,
                                 std::string* out_error);

bool ensure_frontend_stage_parent_dir(const std::filesystem::path& path,
                                      std::string* out_error);
