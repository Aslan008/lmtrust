// templates/cpp/l9_negative_space_test.cpp — Layer 9: Negative Space & Side Effect Absence
#include <gtest/gtest.h>
#include <string>

TEST(L9NegativeSpaceTest, EnsureNoUnexpectedMutationsOrSideEffects) {
    // L9: Verifies what MUST NOT happen (no file creation, no side effects, no unwanted mutation)
    const std::string original = "READ_ONLY_DATA";
    std::string copy = original;

    auto read_only_operation = [](const std::string &data) -> int {
        return static_cast<int>(data.length());
    };

    int len = read_only_operation(copy);
    EXPECT_EQ(len, 14);
    EXPECT_EQ(copy, original); // Negative space: source data was NOT mutated
}
