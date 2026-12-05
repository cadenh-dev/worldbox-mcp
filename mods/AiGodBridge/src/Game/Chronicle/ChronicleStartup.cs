using System;
using System.Threading;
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
        InstallPatch(typeof(WorldAgePatch));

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
    private static long _nextWarningTicks;

    private static int _suppressed;

    internal static void Report(Exception error)
    {
        var now = DateTime.UtcNow;
        var next = Interlocked.Read(ref _nextWarningTicks);
        if (now.Ticks < next ||
            Interlocked.CompareExchange(ref _nextWarningTicks, now.AddMinutes(1).Ticks, next) != next)
        {
            Interlocked.Increment(ref _suppressed);
            return;
        }
        var suppressed = Interlocked.Exchange(ref _suppressed, 0);
        var suffix = suppressed > 0 ? $" ({suppressed} warnings suppressed)" : "";
        Log?.LogWarning($"Could not record Chronicle event{suffix}: {error}");
    }
}
