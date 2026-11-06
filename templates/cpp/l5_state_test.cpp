// templates/cpp/l5_state_test.cpp — Layer 5: State Machine & Transition Rules
#include <gtest/gtest.h>
#include <stdexcept>

enum class EngineState { Stopped, Starting, Running, Terminated };

class MockEngine {
public:
    EngineState state = EngineState::Stopped;

    void start() {
        if (state != EngineState::Stopped) {
            throw std::logic_error("Invalid state transition: engine already running or terminated");
        }
        state = EngineState::Running;
    }

    void stop() {
        state = EngineState::Stopped;
    }
};

TEST(L5StateTest, StateTransitionsAndInvariants) {
    MockEngine engine;
    EXPECT_EQ(engine.state, EngineState::Stopped);

    EXPECT_NO_THROW(engine.start());
    EXPECT_EQ(engine.state, EngineState::Running);

    EXPECT_THROW(engine.start(), std::logic_error);

    engine.stop();
    EXPECT_EQ(engine.state, EngineState::Stopped);
}
