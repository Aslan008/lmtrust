// templates/csharp/L6IntegrationTests.cs — Layer 6: Cross-System / No-Mock E2E Integration
using System;
using Xunit;
using FluentAssertions;

namespace LMTrust.Templates.CSharp;

public class L6IntegrationTests
{
    [Fact]
    public void Test_L6_CrossSystem_EndToEndPipeline()
    {
        // L6: Verifies real end-to-end data flow between components without mocks.
        var parser = new RequestParser();
        var processor = new BusinessPipeline(parser);

        var rawPayload = "{\"command\": \"EXECUTE\", \"amount\": 150}";
        var result = processor.RunPipeline(rawPayload);

        result.Success.Should().BeTrue();
        result.ProcessedAmount.Should().Be(150);
    }
}
