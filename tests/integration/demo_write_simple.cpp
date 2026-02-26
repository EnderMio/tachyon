#include <cstdio>
#include <cstring>

int main(int argc, char** argv) {
    if (argc < 2) {
        printf("Usage: %s <filename> [text]\n", argv[0]);
        return 1;
    }

    const char* filename = argv[1];
    const char* text = (argc >= 3) ? argv[2] : "Hello Tachyon Read Miss!";

    FILE* fp = fopen(filename, "w");
    if (!fp) { perror("fopen"); return 1; }

    // 写入数据
    fwrite(text, 1, strlen(text), fp);
    
    // 强制刷盘，确保 Shim 处理
    fflush(fp);
    fclose(fp);

    printf("[Writer] Wrote to %s: \"%s\"\n", filename, text);
    return 0;
}