using AiGodBridge.Core.Plots;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.Plots;

/// <summary>
/// Projects a game `Plot` onto the CONTRACTS.md §2.6 plot entry.
///
/// Fields used:
/// - `id`: `plot.getID()` (`PlotData.id`).
/// - `type_id`: `plot.getAsset().id`, else the saved `plot.data.plot_type_id`.
/// - `author_actor_id`: `plot.data.founder_id`, mapped by `PlotAuthor` so the
///   game's -1 placeholder becomes null. The live `getAuthor()` is null once
///   the author's unit is gone, while the founder id stays valid and is what
///   the plots window shows as "started by".
/// - `state`: `plot.getState()` (`PlotState` ordinal mapped by
///   `PlotStateNames`; the enum has no reference in `src/Core`).
/// - `progress`: `plot.getProgress() / plot.getProgressMax()`, where
///   `getProgress()` is `PlotData.progress_current` and `getProgressMax()` is
///   `PlotAsset.progress_needed`. The contract field is a 0..1 share.
///
/// The manager can hand back a plot that is already disposed (`data` or the
/// asset cleared) for a frame, so every read is guarded and a plot whose data
/// is gone is reported as null so the list can skip it.
/// </summary>
internal static class PlotMapper
{
    /// <summary>The contract entry, or null when the plot has no usable data.</summary>
    public static JObject? Entry(global::Plot plot)
    {
        var data = plot.data;
        if (data == null)
            return null;

        // `BaseSystemData.id` defaults to -1, so data that never went through
        // `PlotManager.newObject` carries no id a caller could cancel. Leave it
        // out rather than report a -1 the contract cannot use.
        if (data.id <= 0)
            return null;

        var asset = plot.getAsset();
        return new JObject
        {
            ["id"] = data.id,
            ["type_id"] = PlotTypeCatalog.TypeIdOf(asset?.id, data.plot_type_id),
            ["author_actor_id"] = Id(PlotAuthor.FromFounderId(data.founder_id)),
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

    /// <summary>An id key: the number, or an explicit null for no value.</summary>
    private static JToken Id(long? id) => id is long value ? new JValue(value) : JValue.CreateNull();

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
