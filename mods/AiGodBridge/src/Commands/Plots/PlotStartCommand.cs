using System;
using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Core.Plots;
using AiGodBridge.Game;
using AiGodBridge.Game.Plots;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Plots;

/// <summary>
/// Starts one plot with a chosen author. The author must exist and the plot type
/// must be in the catalog; the game's own gates decide the rest, and a refusal
/// becomes `GAME_REJECTED` with the first failed requirement named.
/// </summary>
[AiGodCommand]
internal sealed class PlotStartCommand : AiGodCommandBase
{
    public override string Name => "aigod_plot_start";
    public override string Description =>
        "Starts a plot with an actor as author (forced, the same as the plots editor's "
        + "force button). Returns the new plot id. The game may refuse: money, level, "
        + "renown, role, world laws and the plot's own conditions all gate a start.";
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
        if (!author.isAlive())
            throw new WorldRejection(
                "GAME_REJECTED", FormattableString.Invariant($"actor {authorId} is dead"));

        var library = global::AssetManager.plots_library;
        var asset = library?.get(typeId);
        if (asset == null)
            throw PlotErrors.UnknownType(typeId, KnownTypeIds(library));

        var plotManager = world.plots
            ?? throw new WorldRejection("GAME_REJECTED", "no world loaded");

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
            // A plot's own checks run game code on loose data (a wild actor has no
            // city, a city can lack a leader). That is a refusal, not a bridge bug.
            throw new WorldRejection(
                "GAME_REJECTED",
                PlotMessages.CouldNotStart($"{error.GetType().Name}: {error.Message}"));
        }

        if (!started)
        {
            var reason = PlotStartCheck.Reason(author, asset);
            throw new WorldRejection("GAME_REJECTED", PlotMessages.CouldNotStart(reason));
        }

        var plot = author.plot;
        if (plot == null || ReferenceEquals(plot, previous))
            throw new WorldRejection(
                "GAME_REJECTED", PlotMessages.CouldNotStart("the game created no plot"));

        return new JObject { ["plot_id"] = plot.getID() };
    }

    private static string[] KnownTypeIds(global::PlotsLibrary? library)
    {
        if (library == null)
            return System.Array.Empty<string>();

        var ids = new System.Collections.Generic.List<string>();
        foreach (var asset in library.list)
        {
            if (asset != null && !asset.isTemplateAsset())
                ids.Add(asset.id);
        }

        ids.Sort(System.StringComparer.Ordinal);
        return ids.ToArray();
    }
}
