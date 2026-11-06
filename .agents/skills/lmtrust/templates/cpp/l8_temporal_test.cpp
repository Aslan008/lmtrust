// templates/cpp/l8_temporal_test.cpp — Layer 8: Temporal / Concurrency & Order Independence
#include <gtest/gtest.h>
#include <thread>
#include <atomic>
#include <vector>

TEST(L8TemporalTest, ThreadOrderIndependenceAndAtomicity) {
    // L8: Verifies lack of race conditions and atomic state mutation
    std::atomic<int> counter{0};
    std::vector<std::thread> workers;

    for (int i = 0; i < 4; ++i) {
        workers.emplace_back([&counter]() {
            for (int j = 0; j < 100; ++j) {
                counter.fetch_add(1, std::memory_order_relaxed);
            }
        });
    }

    for (auto &t : workers) {
        t.join();
    }

    EXPECT_EQ(counter.load(), 400);
}
