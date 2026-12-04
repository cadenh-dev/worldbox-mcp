using System;
using System.Collections.Generic;
using AiGodBridge.Core.Plots;

namespace AiGodBridge.Game.Plots;

/// <summary>
/// Names the reason a forced plot start was declined.
///
/// `PlotManager.tryStartPlot` returns only a bool. For the plain path it always
/// returns true; a false means an advanced starter (`try_to_start_advanced`)
/// said no, which the game reports with a `Debug.Log` line or a `WorldTip`.
/// This class reruns the public `PlotAsset` gates in the same order as
/// `PlotsEditor.addAugmentation` (role, force conditions, possible conditions)
/// and names the first one that fails, so the hub gets a usable hint.
/// </summary>
internal static class PlotStartCheck
{
    /// <summary>The first failed gate, or null when every gate passes.</summary>
    public static string? Reason(global::Actor? actor, global::PlotAsset? asset)
    {
        if (actor == null)
            return "author not found";
        if (asset == null)
            return "plot type not found";

        if (!Safe(() => actor.hasKingdom(), false))
            return "author has no kingdom";
        if (!Safe(() => asset.canBeDoneByRole(actor), false))
            return "author role cannot start this plot";

        var forceGate = asset.check_can_be_forced;
        if (forceGate != null && !Safe(() => forceGate(actor), false))
            return "the plot force conditions are not met";

        var possibleGate = asset.check_is_possible;
        if (possibleGate != null && !Safe(() => possibleGate(actor), false))
            return "the plot conditions are not met";

        return FirstScalarMiss(actor, asset);
    }

    /// <summary>
    /// The scalar part of `PlotAsset.checkIsPossible` in the game's order.
    /// Null when the scalars pass, so the caller knows the delegates refused.
    /// </summary>
    private static string? FirstScalarMiss(global::Actor actor, global::PlotAsset asset)
    {
        if (actor.level < asset.min_level)
            return FormattableString.Invariant(
                $"author level {actor.level} is below {asset.min_level}");

        if (actor.renown < asset.min_renown_actor)
            return FormattableString.Invariant(
                $"author renown {actor.renown} is below {asset.min_renown_actor}");

        var kingdom = actor.kingdom;
        if (kingdom != null)
        {
            var renown = Safe(() => kingdom.getRenown(), 0);
            if (renown < asset.min_renown_kingdom)
                return FormattableString.Invariant(
                    $"kingdom renown {renown} is below {asset.min_renown_kingdom}");
        }

        if (asset.requires_diplomacy && !Safe(() => global::WorldLawLibrary.world_law_diplomacy.isEnabled(), true))
            return "the diplomacy law is off";
        if (asset.requires_rebellion && !Safe(() => global::WorldLawLibrary.world_law_rebellions.isEnabled(), true))
            return "the rebellions law is off";

        return null;
    }

    /// <summary>Ids this author could start right now, for a rejection hint.</summary>
    public static List<string> StartableTypeIds(
        global::Actor actor, IEnumerable<global::PlotAsset?> assets)
    {
        var ids = new List<string>();
        foreach (var asset in assets)
        {
            if (asset == null || asset.isTemplateAsset())
                continue;
            if (!Safe(() => asset.canBeDoneByRole(actor), false))
                continue;
            if (!Safe(() => asset.checkIsPossible(actor), false))
                continue;
            ids.Add(asset.id);
        }

        ids.Sort(StringComparer.Ordinal);
        return ids;
    }

    /// <summary>
    /// Evaluate a game probe. A missing manager or an unloaded link throws a
    /// `NullReferenceException` in the game's own code; a diagnostic must never
    /// turn a clean `GAME_REJECTED` into a crash, so a throw reads as false.
    /// </summary>
    private static bool Safe(Func<bool> probe, bool fallback)
    {
        try
        {
            return probe();
        }
        catch (Exception)
        {
            return fallback;
        }
    }

    private static int Safe(Func<int> probe, int fallback)
    {
        try
        {
            return probe();
        }
        catch (Exception)
        {
            return fallback;
        }
    }
}
