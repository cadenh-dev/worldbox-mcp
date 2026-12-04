using System;
using AiGodBridge.Core.Chronicle;
using HarmonyLib;

namespace AiGodBridge.Game.Chronicle;

[HarmonyPatch(typeof(WorldLogMessageExtensions), nameof(WorldLogMessageExtensions.add))]
internal static class WorldLogPatch
{
    private static void Postfix(WorldLogMessage pMessage)
    {
        try
        {
            if (pMessage.asset_id == "auto_tester")
                return;
            ChronicleState.Ring.Append(new RawEventData(pMessage.asset_id, pMessage.timestamp,
                global::Date.getYear(pMessage.timestamp), pMessage.special1, pMessage.special2,
                pMessage.special3, pMessage.unit_id == -1 ? null : pMessage.unit_id,
                pMessage.kingdom_id == -1 ? null : pMessage.kingdom_id, pMessage.x, pMessage.y));
        }
        catch (Exception error)
        {
            ChronicleState.Report(error);
        }
    }
}

[HarmonyPatch(typeof(global::MapBox), nameof(global::MapBox.finishMakingWorld))]
internal static class WorldLoadedPatch
{
    private static void Postfix(global::MapBox __instance)
    {
        try
        {
            var time = __instance.getCurWorldTime();
            ChronicleState.Ring.Append(new RawEventData("aigod_world_loaded", time, global::Date.getYear(time)));
        }
        catch (Exception error)
        {
            ChronicleState.Report(error);
        }
    }
}
