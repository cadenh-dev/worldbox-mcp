using System;
using AiGodBridge.Core.Plots;

namespace AiGodBridge.Game.Plots;

/// <summary>
/// Reads the plot-start gates off the world and hands them to
/// <see cref="PlotStartGate"/>, which owns the order and the messages.
///
/// `PlotManager.tryStartPlot` checks nothing itself: on the plain path it calls
/// `newPlot` and returns true, and on the other path the asset's
/// `try_to_start_advanced` delegate decides. The plots editor
/// (`PlotsEditor.addAugmentation`) runs the role and force checks before it
/// calls the manager; this class runs the same checks, plus the ones
/// `PlotAsset.checkIsPossible` applies to a forced start, so a bridge call
/// refuses exactly where the editor would.
/// </summary>
internal static class PlotStartCheck
{
    /// <summary>The gates for one author and asset, read from the live world.</summary>
    public static PlotGateFacts Facts(global::Actor author, global::PlotAsset asset)
    {
        // `isAlive` is a plain data read; the delegate probes below can throw on
        // an actor without a kingdom or a city, which is a refusal, not a crash.
        var alive = Safe(() => author.isAlive(), false);
        return new PlotGateFacts(
            author.getID(),
            authorIsDead: !alive,
            authorHasPlot: Safe(() => author.hasPlot(), false),
            roleAllowed: Safe(() => asset.canBeDoneByRole(author), false),
            canBeForced: ForceAllowed(author, asset),
            worldLawsAllow: Safe(() => asset.isAllowedByWorldLaws(), false));
    }

    /// <summary>
    /// The first failed gate, or null when every gate passes. Kept for callers
    /// that only want the reason; the command itself reads the facts once and
    /// checks them itself, so a gate is never probed twice.
    /// </summary>
    public static string? Reason(global::Actor author, global::PlotAsset asset) =>
        PlotStartGate.Reject(Facts(author, asset));

    /// <summary>
    /// `check_can_be_forced`, or true when the asset has no such delegate. The
    /// delegates in `PlotsLibrary` read `pActor.kingdom` and `pActor.city`
    /// unguarded, so a wild actor or a leaderless city throws; a throw means the
    /// force path cannot apply, which the gate reports as a refusal.
    /// </summary>
    private static bool ForceAllowed(global::Actor author, global::PlotAsset asset)
    {
        var forceGate = asset.check_can_be_forced;
        return forceGate == null || Safe(() => forceGate(author), false);
    }

    /// <summary>
    /// Evaluate one game probe. A probe reads loose world state (a wild actor
    /// has no city, a city can lack a leader) and throws a
    /// `NullReferenceException` there; a diagnostic must never turn a clean
    /// `GAME_REJECTED` into a crash, so a throw reads as the fallback.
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
}
