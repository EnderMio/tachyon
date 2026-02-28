#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

inline const std::array<uint32_t, 256>& tachyon_crc32_table() {
    static const std::array<uint32_t, 256> table = []() {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < t.size(); ++i) {
            uint32_t c = i;
            for (uint32_t bit = 0; bit < 8; ++bit) {
                c = (c & 1U) ? (0xEDB88320U ^ (c >> 1U)) : (c >> 1U);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

inline uint32_t tachyon_crc32_init() {
    return 0xFFFFFFFFU;
}

inline uint32_t tachyon_crc32_update(uint32_t crc, const uint8_t* data, size_t len) {
    if (!data || len == 0) {
        return crc;
    }

    const auto& table = tachyon_crc32_table();
    uint32_t c = crc;
    for (size_t i = 0; i < len; ++i) {
        c = table[(c ^ data[i]) & 0xFFU] ^ (c >> 8U);
    }
    return c;
}

inline uint32_t tachyon_crc32_finalize(uint32_t crc) {
    return crc ^ 0xFFFFFFFFU;
}

inline uint32_t tachyon_crc32_compute(const uint8_t* data, size_t len) {
    return tachyon_crc32_finalize(tachyon_crc32_update(tachyon_crc32_init(), data, len));
}
