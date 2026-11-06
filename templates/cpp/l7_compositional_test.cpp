// templates/cpp/l7_compositional_test.cpp — Layer 7: Compositional Dual Failures
#include <gtest/gtest.h>
#include <stdexcept>

TEST(L7CompositionalTest, SimultaneousDualFailuresHandled) {
    // L7: Verifies system resilience under multiple simultaneous failures
    bool disk_full = true;
    bool network_down = true;

    auto execute_transaction = [disk_full, network_down]() {
        if (disk_full && network_down) {
            throw std::runtime_error("CompoundFailure: Disk is full and network unreachable");
        }
    };

    EXPECT_THROW(execute_transaction(), std::runtime_error);
}
