using AiGodBridge.Core.Markers;
using Xunit;

namespace AiGodBridge.Tests.Markers;

public sealed class MarkerFadeTests
{
    [Theory]
    [InlineData(-1.0, 0f)]
    [InlineData(0.0, 0f)]
    [InlineData(0.1, 0.5f)]
    [InlineData(0.2, 1f)]
    [InlineData(2.0, 1f)]
    [InlineData(3.6, 1f)]
    [InlineData(3.8, 0.5f)]
    [InlineData(4.0, 0f)]
    [InlineData(5.0, 0f)]
    public void FadesInOver200MsAndOutOver400MsOfAFourSecondMarker(double elapsed, float expected)
    {
        Assert.Equal(expected, MarkerFade.Alpha(elapsed, 4.0), 4);
    }

    [Fact]
    public void ConstantsMatchTheContract()
    {
        Assert.Equal(0.2, MarkerFade.FadeInSeconds);
        Assert.Equal(0.4, MarkerFade.FadeOutSeconds);
    }

    [Fact]
    public void ShortMarkerNeverGetsBrighterThanItsRamps()
    {
        var peak = 0f;
        for (var t = 0.0; t <= 0.5; t += 0.001)
            peak = System.Math.Max(peak, MarkerFade.Alpha(t, 0.5));

        Assert.InRange(peak, 0.8f, 0.9f);
        Assert.Equal(0f, MarkerFade.Alpha(0.5, 0.5));
    }

    [Fact]
    public void AlphaStaysInRange()
    {
        for (var t = -1.0; t < 70; t += 0.037)
            Assert.InRange(MarkerFade.Alpha(t, 60), 0f, 1f);
    }

    [Fact]
    public void MarkerAlphaUsesItsOwnStartAndDuration()
    {
        var request = new MarkerRequest(MarkerKind.Sigil, 1, 1, null, null, 0, 4f, null);
        var marker = new Marker(1, request, 10);
        Assert.Equal(0f, marker.AlphaAt(10));
        Assert.Equal(1f, marker.AlphaAt(12));
        Assert.Equal(0f, marker.AlphaAt(14));
        Assert.Equal(14, marker.ExpiresAt);
    }
}

public sealed class SigilPulseTests
{
    [Fact]
    public void PhaseRepeatsEveryPeriod()
    {
        Assert.Equal(SigilPulse.Phase(0.3), SigilPulse.Phase(0.3 + SigilPulse.PeriodSeconds), 6);
        Assert.InRange(SigilPulse.Phase(5.55), 0.0, 0.999999);
        Assert.InRange(SigilPulse.Phase(-0.1), 0.0, 0.999999);
    }

    [Fact]
    public void RingBreathesAroundOne()
    {
        for (var t = 0.0; t < 3; t += 0.01)
            Assert.InRange(SigilPulse.BreathScale(t), 0.93f, 1.07f);
        Assert.Equal(1f, SigilPulse.BreathScale(0), 5);
    }

    [Fact]
    public void WaveGrowsAndFadesWithinEachPeriod()
    {
        Assert.Equal(1f, SigilPulse.WaveScale(0), 5);
        Assert.Equal(0.7f, SigilPulse.WaveAlpha(0), 5);
        Assert.True(SigilPulse.WaveScale(0.9) > SigilPulse.WaveScale(0.3));
        Assert.True(SigilPulse.WaveAlpha(0.9) < SigilPulse.WaveAlpha(0.3));
        Assert.InRange(SigilPulse.WaveAlpha(1.19), 0f, 0.01f);
    }
}
