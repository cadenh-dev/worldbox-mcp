using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests;

public class SmokeTests
{
    [Fact]
    public void TestProjectRuns()
    {
        "AiGodBridge".Should().Be("AiGodBridge");
    }
}
