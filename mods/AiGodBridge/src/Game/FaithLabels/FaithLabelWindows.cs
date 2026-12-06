using System;
using AiGodBridge.Core.FaithLabels;
using BepInEx.Logging;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.FaithLabels;

internal static class FaithLabelWindows
{
    private static readonly FaithLabelStore Store = new();
    internal static ManualLogSource? Log;
    private static bool _kingdomWarning;
    private static bool _religionWarning;
    private static bool _clearWarning;
    private static bool _refreshWarning;

    internal static void ShowKingdom(global::KingdomWindow __instance)
    {
        try
        {
            if (VisibleLabel(__instance) is string label)
                __instance.showStatRow("Patron god", label, pColor: null, pLocalize: false);
        }
        catch (Exception error)
        {
            WarnOnce(ref _kingdomWarning, "kingdom row", error);
        }
    }

    internal static void ShowReligion(global::ReligionWindow __instance)
    {
        try
        {
            if (VisibleLabel(__instance) is string label)
                __instance.showStatRow("Worshipped by", label, pColor: null, pLocalize: false);
        }
        catch (Exception error)
        {
            WarnOnce(ref _religionWarning, "religion row", error);
        }
    }

    internal static void ClearWorld()
    {
        try
        {
            Store.Clear();
        }
        catch (Exception error)
        {
            WarnOnce(ref _clearWarning, "world clear", error);
        }
    }

    internal static (int Kingdoms, int Religions) Replace(JObject args)
    {
        global::StatsWindow? window = null;
        string? before = null;
        try
        {
            var current = global::ScrollWindow.getCurrentWindow();
            if (current != null && current.screen_id is "kingdom" or "religion" &&
                current.TryGetComponent<global::StatsWindow>(out var stats) &&
                stats.stats_rows_container.isActiveAndEnabled)
            {
                before = VisibleLabel(stats);
                window = stats;
            }
        }
        catch (Exception error)
        {
            WarnOnce(ref _refreshWarning, "window refresh", error);
        }

        var counts = Store.Replace(args);
        try
        {
            if (window != null && before != VisibleLabel(window))
                window.updateStatsRows();
        }
        catch (Exception error)
        {
            WarnOnce(ref _refreshWarning, "window refresh", error);
        }

        return counts;
    }

    private static string? VisibleLabel(global::StatsWindow window)
    {
        if (window == null || WorldGuard.LoadedWorld() == null)
            return null;

        switch (window)
        {
            case global::KingdomWindow kingdoms:
                var kingdom = kingdoms.getMetaObject();
                return kingdom != null && !global::NanoObjectExtensions.isRekt(kingdom) &&
                    Store.TryGetKingdom(kingdom.getID(), out var patron) ? patron : null;
            case global::ReligionWindow religions:
                var religion = religions.getMetaObject();
                return religion != null && !global::NanoObjectExtensions.isRekt(religion) &&
                    Store.TryGetReligion(religion.getID(), out var worshippers) ? worshippers : null;
            default:
                return null;
        }
    }

    private static void WarnOnce(ref bool reported, string kind, Exception error)
    {
        if (reported)
            return;

        reported = true;
        Log?.LogWarning($"Faith labels {kind} failed: {error}");
    }
}
