using System;
using AiGodBridge.Core.CameraWork;
using Xunit;

namespace AiGodBridge.Tests.CameraWork;

public class CameraMotionTests
{
    [Theory]
    [InlineData("Linear", 0.25f, 0.25f)]
    [InlineData("InOutCubic", 0.25f, 0.0625f)]
    [InlineData("InOutCubic", 0.75f, 0.9375f)]
    [InlineData("OutCubic", 0.25f, 0.578125f)]
    public void EasingMapsNormalizedTime(string name, float time, float expected)
    {
        var ease = Enum.Parse<Ease>(name);
        Assert.Equal(expected, Easing.Apply(ease, time));
    }

    [Fact]
    public void TweenInterpolatesAndClampsAllThreeAxes()
    {
        var start = new CameraPose(4, 20, 10);
        var end = new CameraPose(20, 4, 18);
        var tween = new Tween(start, end, 4, Ease.InOutCubic);

        Assert.Equal(start, tween.At(-1));
        var sample = tween.At(1);
        Assert.Equal(5f, sample.X);
        Assert.Equal(19f, sample.Y);
        Assert.Equal(10.5f, sample.Zoom);
        Assert.Equal(end, tween.At(4));
        Assert.Equal(end, tween.At(5));
        Assert.Equal(end, new Tween(start, end, 0, Ease.Linear).At(0));
    }

    [Fact]
    public void FollowResponseComposesAcrossFrames()
    {
        var half = CameraFraming.FollowFactor(0.05);
        Assert.InRange(half, 0.3f, 0.4f);
        Assert.Equal(CameraFraming.FollowFactor(0.1), 1f - (1f - half) * (1f - half), 6);
        Assert.Equal(0f, CameraFraming.FollowFactor(0));
    }

    [Theory]
    [InlineData(400, 300, 2f, 150f)]
    [InlineData(400, 300, 0.5f, 400f)]
    [InlineData(401, 301, 2f, 150.5f)]
    public void FitUsesTheLimitingDimension(int width, int height, float aspect, float expected) =>
        Assert.Equal(expected, CameraFraming.FitZoom(width, height, aspect));

    [Fact]
    public void ShakeIsSeededAndDecaysLinearly()
    {
        const double time = 0.375;
        var sample = new Shake(42, 1, 0.75f).At(time);
        var reference = new Shake(42, 1, 1.5f).At(time);
        Assert.Equal(sample, new Shake(42, 1, 0.75f).At(time));
        Assert.NotEqual(sample, new Shake(43, 1, 0.75f).At(time));
        Assert.InRange(sample.X, -0.5f, 0.5f);
        Assert.InRange(sample.Y, -0.5f, 0.5f);
        Assert.NotEqual(sample.X, sample.Y);
        Assert.Equal(reference.X * (2f / 3f), sample.X, 6);
        Assert.Equal(reference.Y * (2f / 3f), sample.Y, 6);
        Assert.Equal(default, new Shake(42, 1, 0.75f).At(0.75));
        Assert.Equal(default, new Shake(42, 1, 0).At(0));
    }
}
