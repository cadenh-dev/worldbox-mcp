using System;

namespace AiGodBridge.Core.Plots;

/// <summary>
/// The facts the plot-start gates read off the game, taken as booleans so the
/// decision order is testable without a world.
///
/// Every flag means "this gate would pass", except `AuthorIsDead`, which is
/// named after the failure it causes because the game asks it that way.
/// </summary>
public readonly struct PlotGateFacts
{
    public PlotGateFacts(
        long authorId,
        bool authorIsDead,
        bool authorHasPlot,
        bool roleAllowed,
        bool canBeForced,
        bool worldLawsAllow)
    {
        AuthorId = authorId;
        AuthorIsDead = authorIsDead;
        AuthorHasPlot = authorHasPlot;
        RoleAllowed = roleAllowed;
        CanBeForced = canBeForced;
        WorldLawsAllow = worldLawsAllow;
    }

    /// <summary>The author's id, so a message can name the actor.</summary>
    public long AuthorId { get; }

    /// <summary>True when the author is dead (`Actor.isAlive()` is false).</summary>
    public bool AuthorIsDead { get; }

    /// <summary>`Actor.hasPlot()`: the author already leads a plot.</summary>
    public bool AuthorHasPlot { get; }

    /// <summary>`PlotAsset.canBeDoneByRole(author)`: king, leader or clan member.</summary>
    public bool RoleAllowed { get; }

    /// <summary>
    /// `PlotAsset.check_can_be_forced(author)`, or true when the asset has no
    /// such delegate. The delegate throws on an actor without a kingdom or a
    /// city; the caller passes false for that, not the exception.
    /// </summary>
    public bool CanBeForced { get; }

    /// <summary>`PlotAsset.isAllowedByWorldLaws()`: the diplomacy and rebellion laws.</summary>
    public bool WorldLawsAllow { get; }
}

/// <summary>
/// Decides whether a forced plot start may call `tryStartPlot`, and names the
/// first failed gate when it may not (CONTRACTS.md §2.6).
///
/// The order is the plots editor's force path (`PlotsEditor.addAugmentation`:
/// role, then the force delegate), plus the gates `PlotAsset.checkIsPossible`
/// runs on a forced start, in that method's order. `PlotManager.tryStartPlot`
/// checks nothing itself on the plain path, and only the advanced starter's
/// target lookup on the other, so this is the only place a start is gated.
/// </summary>
public static class PlotStartGate
{
    /// <summary>Null when the start may go ahead, else the reason it may not.</summary>
    public static string? Reject(PlotGateFacts facts)
    {
        if (facts.AuthorIsDead)
            return FormattableString.Invariant($"actor {facts.AuthorId} is dead");

        // The plots editor cancels the author's old plot before forcing a new
        // one. A bridge call does not: an unasked cancel would destroy a plot
        // the caller may still want. Report it and let the caller decide.
        if (facts.AuthorHasPlot)
            return FormattableString.Invariant($"actor {facts.AuthorId} already has a plot");

        if (!facts.RoleAllowed)
            return "author role cannot start this plot";

        if (!facts.CanBeForced)
            return "the plot force conditions are not met";

        if (!facts.WorldLawsAllow)
            return "a world law this plot needs is off";

        return null;
    }

    /// <summary>Value of <see cref="NoTargetReason"/> when the type names no target.</summary>
    public const string UnknownTarget = "plot could not start";

    /// <summary>A rite that picks an enemy city as its target.</summary>
    public const string NoEnemyCity = "author's kingdom has no enemy city";

    /// <summary>
    /// What a refused start was looking for, per plot type, or null when the
    /// type is unknown or needs no target.
    ///
    /// `PlotManager.tryStartPlot` returns a bool and takes no reason; the
    /// advanced starters in `PlotsLibrary` return false only after their target
    /// search came up empty, so a false after every gate passed means this.
    /// </summary>
    public static string? NoTargetReason(string? typeId) => typeId switch
    {
        "new_war" => "no kingdom to declare war on",
        "alliance_create" => "no kingdom to ally with",
        "alliance_join" => "no alliance to join",
        "alliance_destroy" => "author's kingdom has no alliance",
        "attacker_stop_war" => "no war the author's kingdom can stop",
        "cause_rebellion" => "author's kingdom has no enemy city that is not a capital",
        // Every other rite that targets an enemy city (`tryStartReligionRiteOnEnemyCity`).
        "summon_meteor_rain" or "summon_earthquake" or "summon_thunderstorm"
            or "summon_stormfront" or "summon_hellstorm" or "summon_demons"
            or "summon_angles" or "summon_skeletons" or "summon_living_plants"
            or "big_cast_madness" or "big_cast_slowness" => NoEnemyCity,
        _ => null,
    };
}
