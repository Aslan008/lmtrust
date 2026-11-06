// templates/rust/l7_compositional.rs — Layer 7: Compositional Dual Failures
use super::*;

#[test]
fn test_l7_compositional_dual_failure_resilience() {
    // L7: Verifies system behaviour when two independent failures trigger simultaneously.
    let mut cluster = NodeCluster::new(2);
    // Induce concurrent disk full and network partition
    cluster.simulate_disk_exhaustion(0);
    cluster.simulate_network_partition(1);

    let result = cluster.dispatch_task("compute_job");
    assert!(
        result.is_err(),
        "Cluster must reject task cleanly under dual failure"
    );
}
