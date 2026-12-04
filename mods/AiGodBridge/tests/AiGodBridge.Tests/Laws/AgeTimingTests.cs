using AiGodBridge.Core.Laws;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Laws;

public sealed class AgeTimingTests
{
    [Theory]
    [InlineData(60f, 0f, 60d)]
    [InlineData(60f, 0.5f, 30d)]
    [InlineData(60f, 1f, 0d)]
    [InlineData(0f, 0f, 0d)]
    public void RemainingTimeUsesTheDurationAndTheProgress(float duration, float progress, double expected)
    {
        AgeTiming.SecondsToNext(duration, progress).Should().Be(expected);
    }

    [Fact]
    public void AFinishedAgeReportsZeroNotNullNegative()
    {
        AgeTiming.SecondsToNext(60f, 1.25f).Should().Be(0d);
    }

    [Fact]
    public void MissingValuesReportZero()
    {
        AgeTiming.SecondsToNext(float.NaN, 0f).Should().Be(0d);
        AgeTiming.SecondsToNext(float.PositiveInfinity, 0f).Should().Be(0d);
        AgeTiming.SecondsToNext(60f, float.NaN).Should().Be(0d);
    }

    [Fact]
    public void AFloatPrecisionDurationKeepsItsFraction()
    {
        AgeTiming.SecondsToNext(1.5f, 0.25f).Should().BeApproximately(1.125d, 1e-6);
    }
}
