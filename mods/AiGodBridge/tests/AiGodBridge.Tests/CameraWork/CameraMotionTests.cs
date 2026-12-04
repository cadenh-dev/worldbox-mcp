using System;
using AiGodBridge.Core.CameraWork;
using Xunit;

namespace AiGodBridge.Tests.CameraWork;

public class CameraMotionTests
{
    [Theory]
    [InlineData("Linear", 0.25f, 0.25f)]
    [InlineData("InOutCubic", 0.25f, 0.0625f)]
    [InlineData("InOutCubic", 0.5f, 0.5f)]
    [InlineData("InOutCubic", 0.75f, 0.9375f)]
    [InlineData("OutCubic", 0.25f, 0.578125f)]
    public void EasingMapsNormalizedTime(string name, float time, float expected)
    {
        var ease = Enum.Parse<Ease>(name);
        Assert.Equal(expected, Easing.Apply(ease, time));
    }

    [Theory]
    [InlineData("Linear")]
    [InlineData("InOutCubic")]
    [InlineData("OutCubic")]
    public void EasingStartsAtZeroEndsAtOneAndNeverGoesBackwards(string name)
    {
        var ease = Enum.Parse<Ease>(name);
        Assert.Equal(0f, Easing.Apply(ease, 0f));
        Assert.Equal(1f, Easing.Apply(ease, 1f));
        Assert.Equal(0f, Easing.Apply(ease, -3f));
        Assert.Equal(1f, Easing.Apply(ease, 3f));

        var previous = 0f;
        for (var step = 1; step <= 100; step++)
        {
            var value = Easing.Apply(ease, step / 100f);
            Assert.InRange(value, previous, 1f);
            previous = value;
        }
    }

    [Fact]
    public void OutCubicLeadsAndInOutCubicTrailsLinearEarly()
    {
        Assert.True(Easing.Apply(Ease.OutCubic, 0.1f) > 0.1f);
        Assert.True(Easing.Apply(Ease.InOutCubic, 0.1f) < 0.1f);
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
    public void TweenMidpointIsHalfwayForEverySymmetricEase()
    {
        var start = new CameraPose(0, 0, 10);
        var end = new CameraPose(100, -50, 30);
        var middle = new Tween(start, end, 3, Ease.InOutCubic).At(1.5);
        Assert.Equal(50f, middle.X, 4);
        Assert.Equal(-25f, middle.Y, 4);
        Assert.Equal(20f, middle.Zoom, 4);
        Assert.Equal(new CameraPose(50, -25, 20), new Tween(start, end, 3, Ease.Linear).At(1.5));
    }

    [Theory]
    [InlineData(-0.501f, false)]
    [InlineData(-0.5f, true)]
    [InlineData(95.5f, true)]
    [InlineData(95.501f, false)]
    public void MapBoundsIncludeBothTileEdges(float coordinate, bool expected) =>
        Assert.Equal(expected, CameraFraming.IsOnMap(coordinate, 96));

    [Theory]
    [InlineData(42L, true)]
    [InlineData(43L, false)]
    [InlineData(null, false)]
    public void FollowRequiresTheOriginalLivingActorId(long? livingActorId, bool expected) =>
        Assert.Equal(expected, CameraFraming.IsFollowTarget(42L, livingActorId));

    [Fact]
    public void FollowResponseComposesAcrossFrames()
    {
        var half = CameraFraming.FollowFactor(0.05);
        Assert.InRange(half, 0.3f, 0.4f);
        Assert.Equal(CameraFraming.FollowFactor(0.1), 1f - (1f - half) * (1f - half), 6);
        Assert.Equal(0f, CameraFraming.FollowFactor(0));
        Assert.Equal(0f, CameraFraming.FollowFactor(-1));
        Assert.InRange(CameraFraming.FollowFactor(10), 0.999f, 1f);
    }

    [Fact]
    public void FollowSmoothingConvergesWithoutOvershootAtAnyFrameRate()
    {
        foreach (var dt in new[] { 1 / 240.0, 1 / 60.0, 1 / 15.0 })
        {
            var position = 0f;
            const float target = 100f;
            for (var elapsed = 0.0; elapsed < 2.0; elapsed += dt)
            {
                var next = position + (target - position) * CameraFraming.FollowFactor(dt);
                Assert.InRange(next, position, target);
                position = next;
            }

            Assert.InRange(position, 99f, target);
        }
    }

    [Theory]
    [InlineData(400, 300, 2f, 1f, 150f)]
    [InlineData(400, 300, 0.5f, 1f, 400f)]
    [InlineData(401, 301, 2f, 1f, 150.5f)]
    [InlineData(400, 300, 2f, 1.1f, 165f)]
    [InlineData(400, 300, 0f, 1f, 200f)]
    public void FitUsesTheLimitingDimension(int width, int height, float aspect, float margin, float expected) =>
        Assert.Equal(expected, CameraFraming.FitZoom(width, height, aspect, margin), 3);

    [Fact]
    public void FitDefaultsToAnEdgeToEdgeMargin() =>
        Assert.Equal(CameraFraming.FitZoom(400, 300, 2f, 1f), CameraFraming.FitZoom(400, 300, 2f));

    [Theory]
    [InlineData(5f, 10f, 100f, 40f, 10f)]
    [InlineData(50f, 10f, 100f, 40f, 50f)]
    [InlineData(500f, 10f, 100f, 40f, 100f)]
    [InlineData(500f, 10f, 100f, 140f, 140f)]
    [InlineData(120f, 10f, 100f, 140f, 120f)]
    public void ZoomIsLimitedByTheGameMaximumOrTheFitZoomWhicheverIsFarther(
        float zoom, float min, float gameMax, float fit, float expected) =>
        Assert.Equal(expected, CameraFraming.LimitZoom(zoom, min, gameMax, fit));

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

    [Fact]
    public void ShakeStaysInsideItsEnvelopeAndScalesWithStrength()
    {
        var full = new Shake(7, 1f, 2f);
        var half = new Shake(7, 0.5f, 2f);
        var moved = false;
        for (var elapsed = 0.0; elapsed < 2.0; elapsed += 1 / 60.0)
        {
            var envelope = (float)(1.0 - elapsed / 2.0);
            var offset = full.At(elapsed);
            Assert.InRange(offset.X, -envelope - 1e-5f, envelope + 1e-5f);
            Assert.InRange(offset.Y, -envelope - 1e-5f, envelope + 1e-5f);
            Assert.Equal(offset.X * 0.5f, half.At(elapsed).X, 6);
            moved |= offset.X != 0f || offset.Y != 0f;
        }

        Assert.True(moved);
        Assert.Equal(default, full.At(-0.1));
        Assert.Equal(default, full.At(5));
    }

    [Fact]
    public void ShakeChangesSmoothlyBetweenNoiseSamples()
    {
        var shake = new Shake(3, 1f, 4f);
        var previous = shake.At(0.5);
        for (var elapsed = 0.5 + 1 / 240.0; elapsed < 1.5; elapsed += 1 / 240.0)
        {
            var offset = shake.At(elapsed);
            // Neighbouring noise samples differ by at most 2, spread over about 24 / 240 of a second.
            Assert.InRange(Math.Abs(offset.X - previous.X), 0f, 0.25f);
            previous = offset;
        }
    }
}
