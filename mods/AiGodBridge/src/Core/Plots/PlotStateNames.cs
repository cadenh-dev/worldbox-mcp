namespace AiGodBridge.Core.Plots;

/// <summary>
/// Maps the game's <c>PlotState</c> ordinal to the contract string (§2.6).
/// The enum has no reference here on purpose: <c>src/Core</c> stays game-free.
/// </summary>
public static class PlotStateNames
{
    public const string Active = "active";
    public const string Finished = "finished";
    public const string Cancelled = "cancelled";

    /// <summary>Value for an ordinal this build does not know.</summary>
    public const string Unknown = "unknown";

    // PlotState: Active = 0, Finished = 1, Cancelled = 2.
    public static string FromOrdinal(int ordinal) => ordinal switch
    {
        0 => Active,
        1 => Finished,
        2 => Cancelled,
        _ => Unknown,
    };
}
