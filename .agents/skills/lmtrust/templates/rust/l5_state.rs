// templates/rust/l5_state.rs — Layer 5: State Machine & Transition Invariants
use super::*;

#[test]
fn test_l5_state_lifecycle_transitions() {
    // L5: Verifies lifecycle transitions and state invariants.
    let mut state_machine = ConnectionFsm::new();
    assert_eq!(state_machine.state(), State::Disconnected);

    assert!(state_machine.connect().is_ok());
    assert_eq!(state_machine.state(), State::Connected);

    // Invalid transition must return error
    let second_connect = state_machine.connect();
    assert!(second_connect.is_err(), "Duplicate connect must be rejected");

    state_machine.disconnect();
    assert_eq!(state_machine.state(), State::Disconnected);
}
