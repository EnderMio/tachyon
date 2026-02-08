#include <cstdio>
#include <cstdlib>
#include <cstring>

// 这是一个纯粹使用标准 C 库 I/O 的程序
// 完全在 Tachyon Shim 的拦截范围内
int main(int argc, char** argv) {
    if (argc < 2) {
        printf("Usage: %s <filename>\n", argv[0]);
        return 1;
    }

    const char* filename = argv[1];
    printf("[Demo] Attempting to fopen('%s', 'r')...\n", filename);

    // 1. 测试 fopen (验证元数据同步)
    FILE* fp = fopen(filename, "r");
    if (!fp) {
        perror("[Demo] fopen failed"); // 如果 Worker 没同步好，这里会报 No such file
        return 1;
    }

    printf("[Demo] fopen success! File handle: %p\n", reinterpret_cast<void*>(fp));

    // 2. 测试 fread (验证读取路径)
    // 目前预期：读取成功，但内容全为 0 (因为还没实现 S3 下载)
    char buffer[64];
    memset(buffer, 0xFF, sizeof(buffer)); // 先填满 FF 方便观察
    size_t bytes_read = fread(buffer, 1, sizeof(buffer), fp);

    printf("[Demo] fread returned %zu bytes.\n", bytes_read);
    printf("[Demo] Content (Hex): ");
    for (size_t i = 0; i < bytes_read; ++i) {
        printf("%02X ", (unsigned char)buffer[i]);
    }
    printf("\n");

    fclose(fp);
    printf("[Demo] fclose success.\n");
    return 0;
}