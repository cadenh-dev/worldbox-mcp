using System;

namespace AiGodBridge.Core.Markers;

// Layout maths in canvas units: x to the right, y up, origin at the bottom-left of the screen.
public static class SigilGeometry
{
    public const float WorldRadiusTiles = 3f;
    public const float MinRadius = 24f;
    public const float MaxRadius = 140f;

    // The ring covers about three tiles, so it grows with the zoom. It stays readable when
    // zoomed far out and does not swallow the screen when zoomed in.
    public static float Radius(float unitsPerTile)
    {
        var radius = WorldRadiusTiles * unitsPerTile;
        if (float.IsNaN(radius))
            return MinRadius;
        return Math.Max(MinRadius, Math.Min(MaxRadius, radius));
    }
}

public static class ViewTest
{
    // True when a box centered on (x, y) with half sizes (halfWidth, halfHeight) touches the screen.
    public static bool Overlaps(float x, float y, float halfWidth, float halfHeight,
        float screenWidth, float screenHeight) =>
        x + halfWidth >= 0 && x - halfWidth <= screenWidth
        && y + halfHeight >= 0 && y - halfHeight <= screenHeight;
}

public struct BubblePlacement
{
    // Bottom-left corner of the box.
    public float Left;
    public float Bottom;
    // Distance from the box's left edge to the tail's center.
    public float TailX;
    // True when the box sits above the anchor and the tail points down.
    public bool TailDown;
}

public static class BubbleLayout
{
    public const float MaxWidth = 320f;
    public const float Padding = 10f;
    public const float TailHeight = 11f;
    public const float TailWidth = 20f;
    public const float CornerRadius = 12f;
    public const float ScreenMargin = 8f;

    // Puts the box above the anchor with the tail tip on the anchor. The box slides sideways to
    // stay on screen and the tail keeps pointing at the anchor. Near the top edge the box goes
    // below the anchor instead and the tail points up.
    public static BubblePlacement Place(float anchorX, float anchorY, float boxWidth, float boxHeight,
        float screenWidth, float screenHeight)
    {
        var left = anchorX - boxWidth / 2f;
        var maxLeft = screenWidth - ScreenMargin - boxWidth;
        left = Math.Max(ScreenMargin, Math.Min(maxLeft, left));
        if (maxLeft < ScreenMargin)
            left = ScreenMargin;

        var tailDown = FitsAbove(anchorY, boxHeight, screenHeight);
        var bottom = tailDown ? anchorY + TailHeight : anchorY - TailHeight - boxHeight;
        var inset = CornerRadius + TailWidth / 2f;
        var tailX = Math.Max(inset, Math.Min(boxWidth - inset, anchorX - left));
        return new BubblePlacement { Left = left, Bottom = bottom, TailX = tailX, TailDown = tailDown };
    }

    private static bool FitsAbove(float anchorY, float boxHeight, float screenHeight) =>
        anchorY + TailHeight + boxHeight <= screenHeight - ScreenMargin;

    // Test horizontal reach before the box slides inward. Vertically the tail and body
    // extend from the anchor on the same side chosen by Place.
    public static bool OverlapsViewport(float anchorX, float anchorY, float boxWidth, float boxHeight,
        float screenWidth, float screenHeight)
    {
        var halfHeight = (TailHeight + boxHeight) / 2f;
        var centerY = FitsAbove(anchorY, boxHeight, screenHeight) ? anchorY + halfHeight : anchorY - halfHeight;
        return ViewTest.Overlaps(anchorX, centerY, boxWidth / 2f, halfHeight, screenWidth, screenHeight);
    }

    // Width of a text block of `naturalWidth` (its unwrapped width): the text wraps at MaxWidth.
    public static float BoxWidth(float naturalTextWidth) =>
        Math.Min(naturalTextWidth, MaxWidth - 2f * Padding) + 2f * Padding;
}
