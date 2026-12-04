using System.Collections.Generic;

namespace AiGodBridge.Core.Laws;

public static class AssetSuggestions
{
    /// <summary>
    /// Closest known asset ids for a rejected id, closest first (five by default).
    /// Used for the `did_you_mean` list of an `UNKNOWN_ASSET` rejection.
    /// </summary>
    public static IReadOnlyList<string> For(string? unknownId, IEnumerable<string> knownIds, int limit = 5) =>
        Suggest.Top(unknownId, knownIds, limit);
}
