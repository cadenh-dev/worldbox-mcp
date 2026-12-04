using System;

namespace AiGodBridge.Core.Markers;

public static class MarkerFade
{
    public const double FadeInSeconds = 0.2;
    public const double FadeOutSeconds = 0.4;

    // Opacity 0..1 of a marker that was shown `elapsed` seconds ago for `duration` seconds.
    // The duration includes both fades: the marker is gone at exactly `duration`.
    // If the duration is shorter than both fades together, the two ramps cut each other
    // off and the marker never reaches full opacity.
    public static float Alpha(double elapsed, double duration)
    {
        if (elapsed <= 0 || elapsed >= duration)
            return 0f;
        var alpha = Math.Min(elapsed / FadeInSeconds, (duration - elapsed) / FadeOutSeconds);
        return (float)Math.Max(0, Math.Min(1, alpha));
    }
}

// The sigil is a ring that breathes and sends out a fading wave once per period.
public static class SigilPulse
{
    public const double PeriodSeconds = 1.2;
    private const double BreathAmount = 0.06;
    private const double WaveGrowth = 0.8;
    private const double WaveStartAlpha = 0.7;

    // Position inside the current period, 0 inclusive to 1 exclusive.
    public static double Phase(double elapsed)
    {
        var phase = (elapsed / PeriodSeconds) % 1.0;
        return phase < 0 ? phase + 1.0 : phase;
    }

    public static float BreathScale(double elapsed) =>
        (float)(1.0 + BreathAmount * Math.Sin(2.0 * Math.PI * Phase(elapsed)));

    public static float WaveScale(double elapsed) => (float)(1.0 + WaveGrowth * Phase(elapsed));

    public static float WaveAlpha(double elapsed) => (float)(WaveStartAlpha * (1.0 - Phase(elapsed)));
}
