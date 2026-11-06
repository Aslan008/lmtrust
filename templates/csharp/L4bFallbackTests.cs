// templates/csharp/L4bFallbackTests.cs — Layer 4b: Fallback & Graceful Degradation
using System;
using Xunit;
using FluentAssertions;

namespace LMTrust.Templates.CSharp;

public class L4bFallbackTests
{
    [Fact]
    public void Test_L4b_Fallback_WhenPrimarySourceFails()
    {
        // L4b: Verifies that when primary channel is unavailable, fallback is triggered cleanly.
        var client = new FallbackServiceClient(primaryAvailable: false);
        var result = client.ExecuteWithFallback();

        result.Should().NotBeNull();
        result.UsedFallback.Should().BeTrue();
        result.Status.Should().Be("DEGRADED_OK");
    }
}
