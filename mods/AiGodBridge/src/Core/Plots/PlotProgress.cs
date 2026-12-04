namespace AiGodBridge.Core.Plots;

/// <summary>
/// Turns a plot's current progress and its target into the 0..1 share that the
/// contract reports. A missing or broken target reads as 0, never as NaN.
/// </summary>
public static class PlotProgress
{
    public static float Fraction(float current, float max)
    {
        if (float.IsNaN(current) || float.IsNaN(max) || max <= 0f)
            return 0f;

        var fraction = current / max;
        if (float.IsNaN(fraction) || fraction < 0f)
            return 0f;
        return fraction > 1f ? 1f : fraction;
    }
}
