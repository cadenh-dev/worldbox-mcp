using System;

namespace AiGodBridge.Core.Plots;

/// <summary>
/// Error messages for the plot commands (CONTRACTS.md §1 and §2.6). The fake
/// handler builds the same strings, so a hub test and the live bridge report a
/// failure the same way.
/// </summary>
public static class PlotMessages
{
    /// <summary>`GAME_REJECTED` when the game refused to start the plot.</summary>
    public static string CouldNotStart(string? reason) =>
        string.IsNullOrEmpty(reason) ? "plot could not start" : $"plot could not start: {reason}";

    /// <summary>
    /// `GAME_REJECTED` for a start the game declined after every gate passed:
    /// the type's own target search found nothing, or the caller had no type.
    /// </summary>
    public static string NoTarget(string? typeId) =>
        CouldNotStart(PlotStartGate.NoTargetReason(typeId) ?? PlotStartGate.UnknownTarget);

    /// <summary>`UNKNOWN_ASSET` for a plot type id that is not in the catalog.</summary>
    public static string UnknownType(string typeId) =>
        FormattableString.Invariant($"unknown plot type '{typeId}'");

    /// <summary>`GAME_REJECTED` when a cancel target is finished or already cancelled.</summary>
    public static string NotActive(long plotId, string state) =>
        FormattableString.Invariant($"plot {plotId} is not active (state {state})");
}
