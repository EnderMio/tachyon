#pragma once

class SharedMemoryManager;
struct FileMeta;
struct SuperBlock;

bool closeout_requires_local_durable_work(SharedMemoryManager& shm,
                                     const SuperBlock* sb,
                                     FileMeta* meta);
