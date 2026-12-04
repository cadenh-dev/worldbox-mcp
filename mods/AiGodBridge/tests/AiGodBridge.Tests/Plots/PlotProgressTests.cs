using AiGodBridge.Core.Plots;
using Xunit;

namespace AiGodBridge.Tests.Plots;

public sealed class PlotProgressTests
{
    [Theory]
    [InlineData(0f, 60f, 0f)]
    [InlineData(30f, 60f, 0.5f)]
    [InlineData(60f, 60f, 1f)]
    [InlineData(200f, 200f, 1f)]
    public void ReturnsTheShareOfTheTarget(float current, float max, float expected)
    {
        Assert.Equal(expected, PlotProgress.Fraction(current, max));
    }

    [Theory]
    [InlineData(0f)]
    [InlineData(-1f)]
    [InlineData(float.NaN)]
    public void GuardsAMissingTarget(float max)
    {
        Assert.Equal(0f, PlotProgress.Fraction(30f, max));
    }

    [Fact]
    public void ClampsAboveTheTarget()
    {
        // `progress_current` can overshoot `progress_target` for one frame.
        Assert.Equal(1f, PlotProgress.Fraction(90f, 60f));
    }

    [Fact]
    public void ClampsNegativeProgress()
    {
        Assert.Equal(0f, PlotProgress.Fraction(-5f, 60f));
    }

    [Fact]
    public void GuardsNaNProgress()
    {
        Assert.Equal(0f, PlotProgress.Fraction(float.NaN, 60f));
    }

    [Fact]
    public void AnInfiniteTargetReadsAsNoProgress()
    {
        // 60 / +inf is 0, not NaN; the share is honestly tiny rather than broken.
        Assert.Equal(0f, PlotProgress.Fraction(60f, float.PositiveInfinity));
    }
}
