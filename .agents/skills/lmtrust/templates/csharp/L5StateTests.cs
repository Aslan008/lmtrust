// templates/csharp/L5StateTests.cs — Layer 5: State Machine & Lifecycle Transitions
using System;
using Xunit;
using FluentAssertions;

namespace LMTrust.Templates.CSharp;

public class L5StateTests
{
    [Fact]
    public void Test_L5_State_LifecycleTransitions()
    {
        // L5: Verifies that state transitions obey lifecycle invariants and invalid transitions throw.
        var fsm = new EntityStateMachine();
        fsm.CurrentState.Should().Be("Created");

        fsm.Initialize();
        fsm.CurrentState.Should().Be("Ready");

        Action invalidAction = () => fsm.Initialize();
        invalidAction.Should().Throw<InvalidOperationException>();

        fsm.Terminate();
        fsm.CurrentState.Should().Be("Terminated");
    }
}
