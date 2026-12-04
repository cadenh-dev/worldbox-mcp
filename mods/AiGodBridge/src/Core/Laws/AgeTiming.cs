using System;

namespace AiGodBridge.Core.Laws;

public static class AgeTiming
{
    /// <summary>
    /// Game seconds left in the current age, from the age duration and the progress
    /// (0..1) of that duration. Mirrors `WorldAgeManager.getTimeTillNextAge`, but a
    /// finished age reports 0 instead of a negative number.
    /// </summary>
    public static double SecondsToNext(float duration, float progress)
    {
        if (float.IsNaN(duration) || float.IsInfinity(duration) || float.IsNaN(progress))
            return 0;

        var remaining = duration * (1d - progress);
        if (double.IsNaN(remaining) || remaining <= 0)
            return 0;

        return remaining;
    }
}
