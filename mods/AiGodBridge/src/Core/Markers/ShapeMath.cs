using System;

namespace AiGodBridge.Core.Markers;

// Alpha masks for the textures the renderer generates once. Each array is row-major with
// row 0 at the bottom, which is how Unity's Texture2D numbers pixels.
public static class ShapeMath
{
    // A ring with soft edges that fills a square texture.
    public static byte[] Ring(int size, float thickness)
    {
        var mask = new byte[size * size];
        var center = (size - 1) / 2f;
        var outer = size / 2f - 1f;
        var mid = outer - thickness / 2f;
        for (var y = 0; y < size; y++)
        {
            for (var x = 0; x < size; x++)
            {
                var distance = (float)Math.Sqrt((x - center) * (x - center) + (y - center) * (y - center));
                mask[y * size + x] = ToByte(thickness / 2f - Math.Abs(distance - mid) + 0.5f);
            }
        }

        return mask;
    }

    // A soft round glow: opaque in the middle, fading to nothing at the edge.
    public static byte[] Glow(int size)
    {
        var mask = new byte[size * size];
        var center = (size - 1) / 2f;
        var radius = size / 2f;
        for (var y = 0; y < size; y++)
        {
            for (var x = 0; x < size; x++)
            {
                var distance = (float)Math.Sqrt((x - center) * (x - center) + (y - center) * (y - center));
                var falloff = Math.Max(0f, 1f - distance / radius);
                mask[y * size + x] = ToByte(falloff * falloff);
            }
        }

        return mask;
    }

    // A rounded square for 9-slice scaling: `radius` pixels of corner on each side.
    public static byte[] RoundedBox(int size, float radius)
    {
        var mask = new byte[size * size];
        var half = size / 2f;
        var inner = half - radius;
        for (var y = 0; y < size; y++)
        {
            for (var x = 0; x < size; x++)
            {
                var dx = Math.Max(Math.Abs(x + 0.5f - half) - inner, 0f);
                var dy = Math.Max(Math.Abs(y + 0.5f - half) - inner, 0f);
                var distance = (float)Math.Sqrt(dx * dx + dy * dy) - radius;
                mask[y * size + x] = ToByte(0.5f - distance);
            }
        }

        return mask;
    }

    // A triangle with its tip at the bottom center and its base along the top edge.
    public static byte[] Tail(int width, int height)
    {
        var mask = new byte[width * height];
        for (var y = 0; y < height; y++)
        {
            var halfWidth = (width / 2f) * (y + 0.5f) / height;
            for (var x = 0; x < width; x++)
                mask[y * width + x] = ToByte(halfWidth - Math.Abs(x + 0.5f - width / 2f) + 0.5f);
        }

        return mask;
    }

    private static byte ToByte(float coverage) =>
        (byte)Math.Round(Math.Max(0f, Math.Min(1f, coverage)) * 255f);
}
