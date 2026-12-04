using System;
using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Core.Plots;
using AiGodBridge.Game;
using AiGodBridge.Game.Plots;
using BepInEx.Logging;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Plots;

/// <summary>
/// Starts one forced plot with a chosen author, the way the plots editor's force
/// button does. Before the start it checks, in the editor's order, that the
/// author is alive, does not already lead a plot, holds one of the asset's
/// roles, passes the asset's force delegate, and that no world law the asset
/// needs is off. A failed check is `GAME_REJECTED` with the first one named.
///
/// `attacker_stop_war` is the one type that can join an existing plot instead of
/// creating one: when another plot of that type already targets the same war,
/// the game links the author to that plot. The returned `plot_id` then belongs
/// to another founder.
/// </summary>
[AiGodCommand]
internal sealed class PlotStartCommand : AiGodCommandBase
{
    private readonly ManualLogSource? _log;

    public PlotStartCommand()
    {
    }

    public PlotStartCommand(ManualLogSource log)
    {
        _log = log;
    }

    public override string Name => "aigod_plot_start";
    public override string Description =>
        "Starts a plot with an actor as author (forced, the same as the plots editor's "
        + "force button). Checked first: the author is alive, the author has no plot, "
        + "the author holds the type's role, the type's force conditions pass, and no "
        + "world law the type needs is off. The game can still find no target; that is "
        + "GAME_REJECTED with the per-type reason. Returns plot_id, which for "
        + "attacker_stop_war can be an existing plot another founder started.";
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("author_actor_id", 1, long.MaxValue)
        .Str("type_id", 64, minLength: 1)
        .Build();

    public override object Execute(JObject args)
    {
        var authorId = Args.Long(args, "author_actor_id", 1, long.MaxValue);
        var typeId = Args.Str(args, "type_id", 64, minLen: 1);
        var world = WorldGuard.RequireWorld();

        var author = world.units?.get(authorId) ?? throw ArgError.NotFound("actor", authorId);

        // The plots editor only offers assets the library lists, never a template.
        var library = global::AssetManager.plots_library;
        var asset = library?.get(typeId);
        if (asset == null || asset.isTemplateAsset())
            throw PlotErrors.UnknownType(typeId, KnownTypeIds(library));

        var plotManager = world.plots
            ?? throw new WorldRejection("GAME_REJECTED", "no world loaded");

        // Every gate is read once, so no delegate runs twice, then the pure
        // decision names the first failure.
        var facts = PlotStartCheck.Facts(author, asset);
        if (PlotStartGate.Reject(facts) is { } gateReason)
            throw new WorldRejection("GAME_REJECTED", PlotMessages.CouldNotStart(gateReason));

        // An advanced starter can return true and still create nothing (it logs
        // "missing start requirements" and returns true). The author's plot link
        // is the only handle on the new plot, so compare it with the old one.
        var previous = author.plot;
        bool started;
        try
        {
            started = plotManager.tryStartPlot(author, asset, true);
        }
        catch (Exception error)
        {
            // An advanced starter runs game code on loose data and can throw
            // after it created the plot. Leaving that plot behind would also
            // leave the author unable to start another one, so drop it.
            DropStrayPlot(plotManager, author, previous);
            _log?.LogWarning(
                $"aigod_plot_start threw for actor {authorId} and type '{typeId}': {error}");
            throw new WorldRejection(
                "GAME_REJECTED",
                PlotMessages.CouldNotStart($"{error.GetType().Name}: {error.Message}"));
        }

        if (!started)
        {
            // Every gate passed, so the type's own target search found nothing.
            DropStrayPlot(plotManager, author, previous);
            throw new WorldRejection("GAME_REJECTED", PlotMessages.NoTarget(typeId));
        }

        var plot = author.plot;
        if (plot == null || ReferenceEquals(plot, previous))
            throw new WorldRejection(
                "GAME_REJECTED", PlotMessages.CouldNotStart("the game created no plot"));

        return new JObject { ["plot_id"] = plot.getID() };
    }

    /// <summary>
    /// Cancels a plot the game created and then abandoned, so a refused start
    /// leaves nothing behind and the author can try again. Only a plot the
    /// author's link moved to counts; a joined `attacker_stop_war` plot is
    /// another founder's and must not be touched.
    /// </summary>
    private static void DropStrayPlot(
        global::PlotManager plotManager, global::Actor author, global::Plot? previous)
    {
        var plot = SafePlot(author);
        if (plot == null || ReferenceEquals(plot, previous))
            return;
        try
        {
            plotManager.cancelPlot(plot);
        }
        catch (Exception)
        {
            // Nothing better to do here: the start is already being refused.
        }
    }

    /// <summary>The author's plot link, or null when reading it throws.</summary>
    private static global::Plot? SafePlot(global::Actor author)
    {
        try
        {
            return author.plot;
        }
        catch (Exception)
        {
            return null;
        }
    }

    private static string[] KnownTypeIds(global::PlotsLibrary? library)
    {
        if (library == null)
            return Array.Empty<string>();

        var ids = new List<string>();
        foreach (var asset in library.list)
        {
            if (asset != null && !asset.isTemplateAsset())
                ids.Add(asset.id);
        }

        return PlotTypeCatalog.SortedIds(ids).ToArray();
    }
}
