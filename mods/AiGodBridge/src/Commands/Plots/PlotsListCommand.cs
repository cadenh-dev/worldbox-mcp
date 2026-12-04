using System.Collections.Generic;
using System.Linq;
using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Plots;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Plots;

/// <summary>
/// Every plot the world holds, newest manager order first is not promised, so
/// the list follows the manager's own order and paginates (CONTRACTS.md §1).
/// </summary>
[AiGodCommand]
internal sealed class PlotsListCommand : AiGodCommandBase
{
    public override string Name => "aigod_plots_list";
    public override string Description =>
        "Lists plots: id, type_id, author_actor_id, state (active|finished|cancelled) "
        + "and progress (0..1 of the plot's target). Paginated with limit/offset.";
    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Int("limit", 1, Paging.MaxLimit, required: false)
        .Int("offset", 0, int.MaxValue, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var plotManager = world.plots;
        var plots = plotManager == null
            ? new List<JObject>()
            : plotManager
                .Where(plot => plot != null)
                // The manager enumerates a hash set; id order keeps pages stable.
                .OrderBy(plot => plot.getID())
                .Select(PlotMapper.Entry)
                .ToList();

        var page = Paging.Apply(plots, args);
        return new JObject
        {
            ["plots"] = new JArray(page.Items),
            ["has_more"] = page.HasMore,
        };
    }
}
