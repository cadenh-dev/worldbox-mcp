namespace AiGodBridge.Core.CameraWork;

internal enum Ease
{
    Linear,
    InOutCubic,
    OutCubic
}

internal static class Easing
{
    // The caller supplies normalized time.
    public static float Apply(Ease ease, float t)
    {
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
