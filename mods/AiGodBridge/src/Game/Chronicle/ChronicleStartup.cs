using System;
using AiGodBridge.Core.Chronicle;
using BepInEx.Logging;

namespace AiGodBridge.Game.Chronicle;

internal sealed class ChronicleStartup : IAiGodStartup
{
    public void Install(AiGodStartupContext ctx)
    {
        ChronicleState.Log = ctx.Log;
        ctx.Harmony.PatchAll(typeof(WorldLogPatch));
        ctx.Harmony.PatchAll(typeof(WorldLoadedPatch));
    }
}

internal static class ChronicleState
{
    internal static readonly EventRing Ring = new();
    internal static ManualLogSource? Log;
    private static DateTime _nextWarning;

    internal static void Report(Exception error)
    {
        var now = DateTime.UtcNow;
        if (now < _nextWarning)
            return;
        _nextWarning = now.AddMinutes(1);
        Log?.LogWarning($"Could not record Chronicle event: {error}");
    }
}
