#include <cassert>
#include <cstdint>
#include <cstring>
#include <iostream>

extern "C" void tachyon_test_posix_probe_reset();
extern "C" void tachyon_test_posix_probe_increment(const char* api_name, std::uint64_t delta);
extern "C" bool tachyon_test_posix_probe_format(char* buffer, std::size_t buffer_size);

int main() {
    tachyon_test_posix_probe_reset();
    tachyon_test_posix_probe_increment("open", 1);
    tachyon_test_posix_probe_increment("write", 3);
    tachyon_test_posix_probe_increment("lseek", 2);
    tachyon_test_posix_probe_increment("close", 1);

    char buffer[1024] = {};
    assert(tachyon_test_posix_probe_format(buffer, sizeof(buffer)));

    const char* text = buffer;
    assert(std::strstr(text, "tachyon_posix_probe_v1") != nullptr);
    assert(std::strstr(text, "open=1") != nullptr);
    assert(std::strstr(text, "write=3") != nullptr);
    assert(std::strstr(text, "lseek=2") != nullptr);
    assert(std::strstr(text, "close=1") != nullptr);
    assert(std::strstr(text, "read=0") != nullptr);
    assert(std::strchr(text, '\n') == nullptr);

    std::cout << "test_shim_posix_probe: ok\n";
    return 0;
}
