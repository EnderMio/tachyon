#pragma once

// 格式化共享内存：初始化 SuperBlock 和 Page 链表
// base_ptr: 共享内存的起始地址
void format_shared_memory(void* base_ptr);