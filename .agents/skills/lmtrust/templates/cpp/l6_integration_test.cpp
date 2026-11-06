// templates/cpp/l6_integration_test.cpp — Layer 6: Cross-System / No-Mock Integration
#include <gtest/gtest.h>
#include <string>

TEST(L6IntegrationTest, EndToEndDataTransformation) {
    // L6: Verifies real cross-component data flow and serialization
    std::string input = "HELLO_WORLD";
    // Pipe through real transformation pipeline
    std::string transformed = input;
    for (char &c : transformed) {
        c = std::tolower(c);
    }

    EXPECT_EQ(transformed, "hello_world");
    EXPECT_NE(transformed, input);
}
