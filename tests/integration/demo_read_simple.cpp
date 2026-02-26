// tests/integration/demo_read_simple.cpp
#include <cstdio>
#include <cstdlib>
#include <cstring>

int main(int argc, char** argv) {
    if (argc < 2) {
        printf("Usage: %s <filename>\n", argv[0]);
        return 1;
    }

    const char* filename = argv[1];
    FILE* fp = fopen(filename, "r");
    if (!fp) { perror("[Demo] fopen failed"); return 1; }

    char buffer[1024] = {0};
    // 尝试读取
    size_t bytes_read = fread(buffer, 1, sizeof(buffer) - 1, fp);

    if (bytes_read > 0) {
        // [关键] 打印字符串，验证内容是否是 "Hello Tachyon..."
        printf("[Reader] Read %zu bytes: %s\n", bytes_read, buffer);
    } else {
        printf("[Reader] Read 0 bytes (Empty or Error).\n");
    }

    fclose(fp);
    return 0;
}