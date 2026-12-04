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
///   once the author is gone, while the founder id stays valid and is what the
///   plots window shows as "started by".
/// - `state`: `plot.getState()` (`PlotState` ordinal mapped by
///   `PlotStateNames`; the enum has no reference in `src/Core`).
/// - `progress`: `plot.getProgress() / plot.getProgressMax()`, where
///   `getProgress()` is `PlotData.progress_current` and `getProgressMax()` is
///   `PlotAsset.progress_needed`. The contract field is a 0..1 share.
///
/// The manager can hand back a plot that is already disposed (`data` or the
/// asset cleared) for a frame, so every read is guarded.
/// </summary>
internal static class PlotMapper
{
    public static JObject Entry(global::Plot plot)
    {
        var data = plot.data;
        var asset = plot.getAsset();
        return new JObject
        {
            ["id"] = SafeId(plot),
            ["type_id"] = PlotTypeCatalog.TypeIdOf(asset?.id, data?.plot_type_id),
            ["author_actor_id"] = data?.founder_id ?? -1L,
            ["state"] = SafeState(plot),
            ["progress"] = Progress(plot),
        };
    }

    /// <summary>The 0..1 progress share, never NaN, infinity or above 1.</summary>
    public static float Progress(global::Plot plot)
    {
        try
        {
            return PlotProgress.Fraction(plot.getProgress(), plot.getProgressMax());
        }
        catch (System.Exception)
        {
            // A disposed plot has no asset to take `progress_needed` from.
            return 0f;
        }
    }

    private static long SafeId(global::Plot plot)
    {
        try
        {
            return plot.getID();
        }
        catch (System.Exception)
        {
            return -1L;
        }
    }

    private static string SafeState(global::Plot plot)
    {
        try
        {
            return PlotStateNames.FromOrdinal((int)plot.getState());
        }
        catch (System.Exception)
        {
            return PlotStateNames.Unknown;
        }
    }
}
