// templates/rust/l8_temporal.rs — Layer 8: Temporal / Concurrency & Order Independence
use super::*;
use std::sync::Arc;
use std::thread;

#[test]
fn test_l8_temporal_thread_order_independence() {
    // L8: Verifies atomicity, concurrency invariance, and lack of race conditions.
    let counter = Arc::new(AtomicCounter::new());
    let mut handles = Vec::new();

    for i in 0..4 {
        let c = Arc::clone(&counter);
        handles.push(thread::spawn(move || {
            c.increment(i * 10);
        }));
    }

    for h in handles {
        h.join().unwrap();
    }

    assert_eq!(counter.get(), 60);
}
