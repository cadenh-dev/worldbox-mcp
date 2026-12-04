using AiGodBridge.Core.Markers;
using Xunit;

namespace AiGodBridge.Tests.Markers;

public sealed class MarkerGeometryTests
{
    [Theory]
    [InlineData(0f, 24f)]
    [InlineData(2f, 24f)]
    [InlineData(10f, 30f)]
    [InlineData(100f, 140f)]
    [InlineData(float.NaN, 24f)]
    public void SigilRadiusGrowsWithZoomWithinLimits(float unitsPerTile, float expected)
    {
        Assert.Equal(expected, SigilGeometry.Radius(unitsPerTile));
    }

    [Theory]
    [InlineData(500f, 500f, 0f, 0f, true)]
    [InlineData(-1f, 500f, 0f, 0f, false)]
    [InlineData(1000.5f, 500f, 0f, 0f, false)]
    [InlineData(500f, -1f, 0f, 0f, false)]
    [InlineData(500f, 600f, 0f, 0f, false)]
    [InlineData(-30f, 500f, 40f, 10f, true)]
    [InlineData(-50f, 500f, 40f, 10f, false)]
    [InlineData(1000f, 595f, 10f, 10f, true)]
    public void ViewTestHidesMarkersOutsideTheScreen(float x, float y, float halfW, float halfH, bool inside)
    {
        Assert.Equal(inside, ViewTest.Overlaps(x, y, halfW, halfH, 1000f, 590f));
    }

    [Theory]
    [InlineData(500, -71, true)]
    [InlineData(500, -72, false)]
    [InlineData(500, 871, true)]
    [InlineData(500, 872, false)]
    [InlineData(-101, 400, false)]
    public void BubbleCullingIncludesTailAndFullBodyOnItsDrawnSide(float x, float y, bool visible)
    {
        Assert.Equal(visible, BubbleLayout.OverlapsViewport(x, y, 200, 60, 1000, 800));
    }

    [Fact]
    public void BubbleSitsAboveTheAnchorWithTheTailOnIt()
    {
        var place = BubbleLayout.Place(500, 300, 200, 60, 1000, 800);
        Assert.True(place.TailDown);
        Assert.Equal(400f, place.Left);
        Assert.Equal(300f + BubbleLayout.TailHeight, place.Bottom);
        Assert.Equal(100f, place.TailX);
    }

    [Fact]
    public void BubbleSlidesBackOnScreenAndTheTailStillPointsAtTheAnchor()
    {
        var left = BubbleLayout.Place(40, 300, 200, 60, 1000, 800);
        Assert.Equal(BubbleLayout.ScreenMargin, left.Left);
        Assert.Equal(40f - BubbleLayout.ScreenMargin, left.TailX);

        var right = BubbleLayout.Place(950, 300, 200, 60, 1000, 800);
        Assert.Equal(1000f - BubbleLayout.ScreenMargin - 200f, right.Left);
        Assert.Equal(950f - right.Left, right.TailX);
    }

    [Fact]
    public void TailStaysInsideTheRoundedCorners()
    {
        var far = BubbleLayout.Place(-500, 300, 200, 60, 1000, 800);
        Assert.Equal(BubbleLayout.CornerRadius + BubbleLayout.TailWidth / 2f, far.TailX);
        var beyond = BubbleLayout.Place(5000, 300, 200, 60, 1000, 800);
        Assert.Equal(200f - BubbleLayout.CornerRadius - BubbleLayout.TailWidth / 2f, beyond.TailX);
    }

    [Fact]
    public void BubbleGoesBelowTheAnchorNearTheTopEdge()
    {
        var place = BubbleLayout.Place(500, 780, 200, 60, 1000, 800);
        Assert.False(place.TailDown);
        Assert.Equal(780f - BubbleLayout.TailHeight - 60f, place.Bottom);
    }

    [Fact]
    public void BubbleWiderThanTheScreenStartsAtTheMargin()
    {
        var place = BubbleLayout.Place(100, 300, 400, 60, 300, 800);
        Assert.Equal(BubbleLayout.ScreenMargin, place.Left);
    }

    [Fact]
    public void LongTextWrapsAtMaxWidth()
    {
        Assert.Equal(BubbleLayout.MaxWidth, BubbleLayout.BoxWidth(2000f));
        Assert.Equal(80f + 2f * BubbleLayout.Padding, BubbleLayout.BoxWidth(80f));
        Assert.Equal(320f, BubbleLayout.MaxWidth);
    }
}

public sealed class ShapeMathTests
{
    [Fact]
    public void RingIsHollowAndSymmetric()
    {
        const int size = 64;
        var ring = ShapeMath.Ring(size, 6f);
        Assert.Equal(size * size, ring.Length);
        Assert.Equal(0, ring[32 * size + 32]);
        Assert.Equal(0, ring[0]);
        // On the band at the right of the center.
        Assert.Equal(255, ring[32 * size + 60]);
        for (var i = 0; i < size; i++)
            Assert.Equal(ring[32 * size + i], ring[31 * size + (size - 1 - i)]);
    }

    [Fact]
    public void GlowFadesFromTheCenterToTheEdge()
    {
        const int size = 32;
        var glow = ShapeMath.Glow(size);
        Assert.True(glow[16 * size + 16] > 200);
        Assert.True(glow[16 * size + 26] < glow[16 * size + 20]);
        Assert.Equal(0, glow[0]);
        Assert.Equal(0, glow[16 * size + 31]);
    }

    [Fact]
    public void RoundedBoxHasOpaqueMiddleAndClearCorners()
    {
        const int size = 48;
        var box = ShapeMath.RoundedBox(size, 16f);
        Assert.Equal(255, box[24 * size + 24]);
        Assert.Equal(255, box[24 * size + 1]);
        Assert.Equal(0, box[0]);
        Assert.Equal(0, box[size * size - 1]);
        Assert.Equal(255, box[16 * size + 16]);
    }

    [Fact]
    public void TailPointsDownFromItsBase()
    {
        const int width = 20;
        const int height = 11;
        var tail = ShapeMath.Tail(width, height);
        Assert.Equal(width * height, tail.Length);
        // Top row (the base) is wide, bottom row (the tip) is narrow.
        Assert.Equal(255, tail[(height - 1) * width + 10]);
        Assert.Equal(255, tail[(height - 1) * width + 2]);
        Assert.Equal(0, tail[0]);
        Assert.Equal(0, tail[width - 1]);
        Assert.True(tail[10] > 0);
    }
}
