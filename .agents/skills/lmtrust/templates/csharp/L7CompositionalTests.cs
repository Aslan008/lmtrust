// templates/csharp/L7CompositionalTests.cs — Layer 7: Compositional / Simultaneous Dual Failures
using System;
using Xunit;
using FluentAssertions;

namespace LMTrust.Templates.CSharp;

public class L7CompositionalTests
{
    [Fact]
    public void Test_L7_Compositional_SimultaneousDualFailures()
    {
        // L7: Verifies system resilience when two independent failure modes occur at once.
        var cache = new FaultyCache();
        var database = new FaultyDatabase();
        var manager = new ResilientEntityManager(cache, database);

        // Failure 1: Cache is corrupt; Failure 2: DB connection drops
        cache.SimulateCorruption();
        database.SimulateNetworkDrop();

        Action act = () => manager.FetchOrRecover("entity-42");
        act.Should().Throw<SystemRecoveryFailedException>()
           .WithMessage("*both cache and database failed*");
    }
}
