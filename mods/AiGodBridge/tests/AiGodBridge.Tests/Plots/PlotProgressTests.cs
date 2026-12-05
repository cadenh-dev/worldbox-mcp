using AiGodBridge.Core.Plots;
using Xunit;

namespace AiGodBridge.Tests.Plots;

public sealed class PlotProgressTests
{
    [Theory]
    [InlineData(0f, 0f, 60f, 0f)]
    [InlineData(30f, 0f, 60f, 0.5f)] // Earned progress before the display updates.
    [InlineData(0f, 30f, 60f, 0.5f)] // Saved progress immediately after loading.
    [InlineData(30f, 15f, 60f, 0.5f)]
    [InlineData(15f, 30f, 60f, 0.5f)]
    [InlineData(60f, 60f, 60f, 1f)]
    [InlineData(200f, 200f, 200f, 1f)]
    public void ReturnsTheLargerShareOfTheTarget(float earned, float saved, float max, float expected)
    {
        Assert.Equal(expected, PlotProgress.Fraction(earned, saved, max));
    }

    [Theory]
    [InlineData(0f)]
    [InlineData(-1f)]
    [InlineData(float.NaN)]
    public void GuardsAMissingTarget(float max)
    {
        Assert.Equal(0f, PlotProgress.Fraction(30f, 20f, max));
    }

    [Theory]
    [InlineData(90f, 30f)]
    [InlineData(30f, 90f)]
    public void ClampsAboveTheTarget(float earned, float saved)
    {
        Assert.Equal(1f, PlotProgress.Fraction(earned, saved, 60f));
    }

    [Fact]
    public void ClampsNegativeProgress()
    {
        Assert.Equal(0f, PlotProgress.Fraction(-5f, -10f, 60f));
    }

    [Theory]
    [InlineData(float.NaN, float.NaN, 0f)]
    [InlineData(float.NaN, 30f, 0.5f)]
    [InlineData(30f, float.NaN, 0.5f)]
    public void IgnoresNaNProgress(float earned, float saved, float expected)
    {
        Assert.Equal(expected, PlotProgress.Fraction(earned, saved, 60f));
    }

    [Fact]
    public void AnInfiniteTargetReadsAsNoProgress()
    {
        Assert.Equal(0f, PlotProgress.Fraction(60f, 30f, float.PositiveInfinity));
    }
}
