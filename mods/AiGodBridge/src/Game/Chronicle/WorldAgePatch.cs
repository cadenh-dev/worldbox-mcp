using System;
using AiGodBridge.Core.Chronicle;
using HarmonyLib;

namespace AiGodBridge.Game.Chronicle;

// Natural rollover, explicit advances and edits to the current slot all set the age here.
[HarmonyPatch(typeof(WorldAgeManager), nameof(WorldAgeManager.setCurrentAge))]
internal static class WorldAgePatch
{
    private static void Prefix(WorldAgeManager __instance, out string? __state)
    {
        __state = __instance.getCurrentAge()?.id;
    }

    private static void Postfix(WorldAgeManager __instance, string? __state)
    {
        try
        {
            var world = global::World.world;
            // World initialization is reported by WorldLoadedPatch.
            if (global::Config.worldLoading || world == null || world.era_manager != __instance)
                return;

            var time = world.getCurWorldTime();
            var entry = AgeChangedEvent.Create(__instance.getCurrentAge()?.id, __state,
                time, global::Date.getYear(time));
            if (entry != null)
                ChronicleState.Ring.Append(entry);
        }
        catch (Exception error)
        {
            ChronicleState.Report(error);
        }
    }
}
