#include <iostream>

namespace tachyon {
namespace core {

// 只是一个简单的函数，确保静态库不为空
void InitTachyon() {
    std::cout << "Tachyon Core Initialized" << std::endl;
}

}
}