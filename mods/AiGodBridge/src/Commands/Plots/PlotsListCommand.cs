using System.Collections.Generic;
using System.Linq;
using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Plots;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Plots;

/// <summary>
/// Every plot the world's manager holds. The game removes a plot a moment after
/// it finishes, so the list is effectively the active plots; the `state` field
/// says which is which. Order is plot id so pages stay stable.
/// </summary>
[AiGodCommand]
internal sealed class PlotsListCommand : AiGodCommandBase
{
    public override string Name => "aigod_plots_list";
    public override string Description =>
        "Lists the world's plots: id, type_id, author_actor_id (null when unknown), "
        + "state (active|finished|cancelled|unknown) and progress (0..1 of the plot's "
        + "target). The game drops a plot a moment after it finishes, so the list is "
        + "effectively the active plots. Paginated with limit/offset; use limit 500 "
        + "for a full read.";
    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Int("limit", 1, Paging.MaxLimit, required: false)
        .Int("offset", 0, int.MaxValue, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        // Arguments first: a bad page window is BAD_ARGS even with no world.
        var limit = Args.Int(args, "limit", 1, Paging.MaxLimit, Paging.DefaultLimit);
        var offset = Args.Int(args, "offset", 0, int.MaxValue, 0);

        var world = WorldGuard.RequireWorld();
        var plotManager = world.plots;
        var plots = plotManager == null
            ? new List<JObject>()
            : plotManager
                .Where(plot => plot?.data != null)
                // The manager enumerates a hash set; id order keeps pages stable.
                .OrderBy(plot => plot.data.id)
                .Select(plot => PlotMapper.Entry(plot))
                .Where(entry => entry != null)
                .Select(entry => entry!)
                .ToList();

        var page = Paging.Apply(plots, limit, offset);
        return new JObject
        {
            ["plots"] = new JArray(page.Items),
            ["has_more"] = page.HasMore,
        };
    }
}
