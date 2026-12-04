using System;
using AiGodBridge.Core.Chronicle;
using BepInEx.Logging;

namespace AiGodBridge.Game.Chronicle;

internal sealed class ChronicleStartup : IAiGodStartup
{
    public void Install(AiGodStartupContext ctx)
    {
        ChronicleState.Log = ctx.Log;
        InstallPatch(typeof(WorldLogPatch));
        InstallPatch(typeof(WorldLoadedPatch));

        void InstallPatch(Type patch)
        {
            try
            {
                ctx.Harmony.PatchAll(patch);
            }
            catch (Exception error)
            {
                ctx.Log.LogError($"Could not install {patch.Name}: {error}");
            }
        }
    }
}

internal static class ChronicleState
{
    internal static readonly EventRing Ring = new();
    internal static ManualLogSource? Log;
    private static DateTime _nextWarning;

    private static int _suppressed;

    internal static void Report(Exception error)
    {
        var now = DateTime.UtcNow;
        if (now < _nextWarning)
        {
            _suppressed++;
            return;
        }
        _nextWarning = now.AddMinutes(1);
        Log?.LogWarning($"Could not record Chronicle event ({_suppressed} warnings suppressed): {error}");
        _suppressed = 0;
    }
}
