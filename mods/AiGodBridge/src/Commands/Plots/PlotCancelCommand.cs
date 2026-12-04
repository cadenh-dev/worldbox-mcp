using AiGodBridge.Core;
using AiGodBridge.Core.Plots;
using AiGodBridge.Game;
using AiGodBridge.Game.Plots;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Plots;

/// <summary>
/// Cancels one active plot through `PlotManager.cancelPlot`, which runs the
/// game's own `finishPlot(Cancelled)` path (stats, supporter cleanup, animation).
/// </summary>
[AiGodCommand]
internal sealed class PlotCancelCommand : AiGodCommandBase
{
    public override string Name => "aigod_plot_cancel";
    public override string Description =>
        "Cancels one active plot. A finished or already cancelled plot is refused.";
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("plot_id", 1, long.MaxValue)
        .Build();

    public override object Execute(JObject args)
    {
        var plotId = Args.Long(args, "plot_id", 1, long.MaxValue);
        var world = WorldGuard.RequireWorld();
        var plotManager = world.plots
            ?? throw new WorldRejection("GAME_REJECTED", "no world loaded");

        var plot = plotManager.get(plotId) ?? throw ArgError.NotFound("plot", plotId);
        var state = PlotStateNames.FromOrdinal((int)plot.getState());
        if (!plot.isActive())
            throw new WorldRejection("GAME_REJECTED", PlotMessages.NotActive(plotId, state));

        plotManager.cancelPlot(plot);
        return new JObject { ["cancelled"] = true };
    }
}
