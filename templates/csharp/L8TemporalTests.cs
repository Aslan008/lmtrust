// templates/csharp/L8TemporalTests.cs — Layer 8: Temporal / Order Independence & Concurrency
using System;
using System.Threading.Tasks;
using Xunit;
using FluentAssertions;

namespace LMTrust.Templates.CSharp;

public class L8TemporalTests
{
    [Fact]
    public async Task Test_L8_Temporal_ConcurrentAccessAndOrderIndependence()
    {
        // L8: Verifies thread-safety, race condition absence, and order independence.
        var counter = new ConcurrentSafeAccumulator();

        var task1 = Task.Run(() => counter.Add(50));
        var task2 = Task.Run(() => counter.Add(100));

        await Task.WhenAll(task1, task2);
        counter.Total.Should().Be(150);
    }
}
