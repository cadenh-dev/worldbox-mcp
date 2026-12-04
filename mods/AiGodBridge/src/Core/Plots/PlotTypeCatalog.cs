using System;
using System.Collections.Generic;

namespace AiGodBridge.Core.Plots;

/// <summary>
/// Lookup helper for plot type ids. The catalog itself lives in the game
/// (`AssetManager.plots_library`), so the caller passes the known ids in.
/// </summary>
public static class PlotTypeCatalog
{
    /// <summary>Suggestions for an `UNKNOWN_ASSET` rejection, closest first.</summary>
    public static IReadOnlyList<string> UnknownTypeSuggestions(
        string requested, IEnumerable<string> knownIds) => Suggest.Top(requested, knownIds);

    /// <summary>Group of a plot asset; the contract needs a non-empty string.</summary>
    public static string GroupOf(string? groupId) =>
        string.IsNullOrEmpty(groupId) ? "unknown" : groupId!;

    /// <summary>Type id reported for a plot; the contract needs a non-empty string.</summary>
    public static string TypeIdOf(string? assetId, string? dataId)
    {
        if (!string.IsNullOrEmpty(assetId))
            return assetId!;
        return string.IsNullOrEmpty(dataId) ? "unknown" : dataId!;
    }

    /// <summary>Stable order for the type list: id ascending, ordinal.</summary>
    public static List<string> SortedIds(IEnumerable<string> ids)
    {
        var list = new List<string>(ids);
        list.Sort(StringComparer.Ordinal);
        return list;
    }
}
