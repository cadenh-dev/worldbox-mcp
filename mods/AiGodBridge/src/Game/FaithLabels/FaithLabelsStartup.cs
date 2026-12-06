using System;
using HarmonyLib;

namespace AiGodBridge.Game.FaithLabels;

internal sealed class FaithLabelsStartup : IAiGodStartup
{
    public void Install(AiGodStartupContext ctx)
    {
        FaithLabelWindows.Log = ctx.Log;
        Patch(typeof(global::KingdomWindow), "showStatsRows", nameof(FaithLabelWindows.ShowKingdom));
        Patch(typeof(global::ReligionWindow), "showStatsRows", nameof(FaithLabelWindows.ShowReligion));
        Patch(typeof(global::MapBox), "clearWorld", nameof(FaithLabelWindows.ClearWorld), prefix: true);

        void Patch(Type type, string method, string handler, bool prefix = false)
        {
            try
            {
                var target = AccessTools.DeclaredMethod(type, method, Type.EmptyTypes);
                if (target == null)
                {
                    ctx.Log.LogWarning($"Faith labels could not find {type.Name}.{method}");
                    return;
                }

                var patch = new HarmonyMethod(typeof(FaithLabelWindows), handler);
                if (prefix)
                    ctx.Harmony.Patch(target, prefix: patch);
                else
                    ctx.Harmony.Patch(target, postfix: patch);
            }
            catch (Exception error)
            {
                ctx.Log.LogWarning($"Faith labels could not patch {type.Name}.{method}: {error}");
            }
        }
    }
}
