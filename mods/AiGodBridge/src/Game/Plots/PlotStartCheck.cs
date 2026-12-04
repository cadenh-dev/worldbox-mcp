using System;
using System.Collections.Generic;
using AiGodBridge.Core.Plots;

namespace AiGodBridge.Game.Plots;

/// <summary>
/// Names the reason a forced plot start was declined.
///
/// `PlotManager.tryStartPlot` returns only a bool. On the plain path it always
/// returns true; a false comes from an advanced starter (`try_to_start_advanced`)
/// which the game reports with a `Debug.Log` line or a `WorldTip` and no error
/// object. This class reruns the public `PlotAsset` gates and the scalar parts of
/// `PlotAsset.checkIsPossible` and names the first one that fails.
///
/// Order is most concrete first: a missing kingdom, the author's role, the
/// numeric requirements, the world laws, then the two delegates. A delegate has
/// no name of its own, so a delegate is only blamed once every named gate passed.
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

        if (ScalarMiss(actor, asset) is { } scalarMiss)
            return scalarMiss;

        if (!Safe(() => asset.isAllowedByWorldLaws(), true))
            return "a world law this plot needs is off";

        var forceGate = asset.check_can_be_forced;
        if (forceGate != null && !Safe(() => forceGate(actor), false))
            return "the plot force conditions are not met";

        var possibleGate = asset.check_is_possible;
        if (possibleGate != null && !Safe(() => possibleGate(actor), false))
            return "the plot conditions are not met";

        // Every named gate passed, so the advanced starter refused for its own
        // reason (no war target, no enemy city, no alliance to join).
        return null;
    }

    /// <summary>
    /// The scalar requirements from `PlotAsset.checkIsPossible`, in the game's
    /// order. Null when they all pass.
    /// </summary>
    private static string? ScalarMiss(global::Actor actor, global::PlotAsset asset)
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

        return null;
    }

    /// <summary>
    /// Evaluate one game probe. A probe reads loose world state (a wild actor has
    /// no city, a city can lack a leader) and throws a `NullReferenceException`
    /// there; a diagnostic must never turn a clean `GAME_REJECTED` into a crash,
    /// so a throw reads as the fallback.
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
