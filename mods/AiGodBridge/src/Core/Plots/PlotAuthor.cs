namespace AiGodBridge.Core.Plots;

/// <summary>
/// Reads the plot author id the contract reports (CONTRACTS.md §2.6).
///
/// The game keeps the founder on `PlotData.founder_id`, a long that defaults to
/// -1 and is also the "no author" value in a save. The contract wants either a
/// real actor id or null, never a placeholder, so the -1 is dropped here rather
/// than in the mapper.
/// </summary>
public static class PlotAuthor
{
    /// <summary>The founder id when it names an actor, else null.</summary>
    public static long? FromFounderId(long? founderId) =>
        founderId is long id && id > 0 ? id : null;
}
