#include <cstdio>
#include <cstring>
#include <iostream>
#include <vector>

// 一个标准的写文件、读文件流程
int main() {
    const char* filename = "/tachyon/test_data.dat"; // 注意：前缀匹配 /tachyon/
    
    std::cout << "[App] Starting IO Demo..." << std::endl;

    // 1. 写文件
    FILE* fp = fopen(filename, "w");
    if (!fp) {
        perror("[App] fopen(w) failed");
        return 1;
    }
    std::cout << "[App] File opened for writing: " << filename << std::endl;

    const char* data = "Hello, Tachyon! This data is in Shared Memory.";
    size_t len = strlen(data);
    
    size_t written = fwrite(data, 1, len, fp);
    std::cout << "[App] Wrote " << written << " bytes." << std::endl;
    
    fclose(fp);
    std::cout << "[App] File closed." << std::endl;

    // 2. 读文件 (验证写入是否成功)
    fp = fopen(filename, "r");
    if (!fp) {
        perror("[App] fopen(r) failed");
        return 1;
    }
    
    char buffer[128] = {0};
    size_t read = fread(buffer, 1, sizeof(buffer), fp);
    std::cout << "[App] Read back " << read << " bytes: [" << buffer << "]" << std::endl;

    fclose(fp);

    // 3. 校验内容
    if (std::strcmp(data, buffer) == 0) {
        std::cout << "[App] >>> SUCCESS: Data Integrity Verified!" << std::endl;
        return 0;
    } else {
        std::cerr << "[App] >>> FAILED: Data Mismatch!" << std::endl;
        return 1;
    }
}