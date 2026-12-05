using System;

namespace AiGodBridge.Core.Plots;

/// <summary>
/// Reports the larger of a plot's earned and saved progress as a 0..1 share.
/// A missing or broken target reads as 0.
/// </summary>
public static class PlotProgress
{
    public static float Fraction(float earned, float saved, float max)
    {
        if (float.IsNaN(max) || max <= 0f)
            return 0f;

        if (float.IsNaN(earned))
            earned = 0f;
        if (float.IsNaN(saved))
            saved = 0f;

        var fraction = Math.Max(earned, saved) / max;
        if (float.IsNaN(fraction) || fraction < 0f)
            return 0f;
        return fraction > 1f ? 1f : fraction;
    }
}
