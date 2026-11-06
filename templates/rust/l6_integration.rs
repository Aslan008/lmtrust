// templates/rust/l6_integration.rs — Layer 6: Cross-System / No-Mock E2E Integration
use super::*;

#[test]
fn test_l6_integration_end_to_end() {
    // L6: Verifies un-mocked cross-component data flow and serialization consistency.
    let config = Config::from_raw_str("port = 8080\nenabled = true").expect("Valid config");
    let server = ServerEngine::init(config).expect("Server init");
    let response = server.handle_raw_request("PING");

    assert_eq!(response.status_code, 200);
    assert_eq!(response.body, "PONG");
}
