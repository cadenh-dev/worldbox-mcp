using AiGodBridge.Core.Plots;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.Plots;

/// <summary>
/// Projects a game `Plot` onto the CONTRACTS.md §2.6 plot entry.
///
/// Fields used:
/// - `id`: `plot.getID()` (`PlotData.id`).
/// - `type_id`: `plot.getAsset().id`, else the saved `plot.data.plot_type_id`.
/// - `author_actor_id`: `plot.data.founder_id`. The live `getAuthor()` is null
///   once the author is gone, while the founder id stays valid.
/// - `state`: `plot.getState()` (`PlotState` ordinal mapped by
///   `PlotStateNames`; the enum has no reference in `src/Core`).
/// - `progress`: `plot.getProgress() / plot.getProgressMax()`, where
///   `getProgress()` is `PlotData.progress_current` and `getProgressMax()` is
///   `PlotAsset.progress_needed`. The contract field is a 0..1 share.
/// </summary>
internal static class PlotMapper
{
    public static JObject Entry(global::Plot plot)
    {
        var state = PlotStateNames.FromOrdinal((int)plot.getState());
        return new JObject
        {
            ["id"] = plot.getID(),
            ["type_id"] = PlotTypeCatalog.TypeIdOf(plot.getAsset()?.id, plot.data.plot_type_id),
            ["author_actor_id"] = plot.data.founder_id,
            ["state"] = state,
            ["progress"] = Progress(plot),
        };
    }

    /// <summary>The 0..1 progress share, never NaN, infinity or above 1.</summary>
    public static float Progress(global::Plot plot) =>
        PlotProgress.Fraction(plot.getProgress(), plot.getProgressMax());
}
