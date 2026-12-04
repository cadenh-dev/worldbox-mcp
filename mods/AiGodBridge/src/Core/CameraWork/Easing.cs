namespace AiGodBridge.Core.CameraWork;

internal enum Ease
{
    Linear,
    InOutCubic,
    OutCubic
}

internal static class Easing
{
    /// <summary>Map normalized time (clamped to 0..1) to progress from 0 to 1.</summary>
    public static float Apply(Ease ease, float t)
    {
        t = t < 0f ? 0f : t > 1f ? 1f : t;
        switch (ease)
        {
            case Ease.InOutCubic:
                return t < 0.5f ? 4f * Cube(t) : 1f - 4f * Cube(1f - t);
            case Ease.OutCubic:
                return 1f - Cube(1f - t);
            default:
                return t;
        }
    }

    private static float Cube(float v) => v * v * v;
}
