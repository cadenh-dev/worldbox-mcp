using System;
using AiGodBridge.Core;
using AiGodBridge.Core.Kingdoms;
using AiGodBridge.Game;
using AiGodBridge.Game.Kingdoms;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Kingdoms;

/// <summary>
/// <c>aigod_kingdom_set</c>: rename a kingdom, recolor it, or both. Omitted
/// arguments leave that field alone. Returns the kingdom's <c>MetaSummary</c>
/// after the change.
/// </summary>
[AiGodCommand]
internal sealed class KingdomSetCommand : AiGodCommandBase
{
    public override string Name => "aigod_kingdom_set";

    public override string Description =>
        "Renames a kingdom (1 to 40 characters after trimming) and/or changes its color by an "
        + "index into the game's kingdom color list, the way the kingdom customize window does. "
        + "Omitted arguments are left alone. Updates the cached kingdom name in wars, books, "
        + "religions and the other meta objects, and redraws banners and map borders for a color "
        + "change. Returns the kingdom summary after the change.";

    // Changes the world, so it is an action, not a read.
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("kingdom_id", 0, long.MaxValue)
        .Str("name", MetaName.MaxLength, required: false, minLength: MetaName.MinLength)
        // The upper bound is the color library size, which is game state, so the
        // schema only keeps the index non-negative; Execute checks the real range.
        .Int("color_index", 0, int.MaxValue, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var kingdomId = Args.Long(args, "kingdom_id", 0, long.MaxValue);
        // Validate every argument before the first change, so a bad name or index
        // never half-applies.
        var name = ReadName(args);
        var colorIndex = Args.OptionalInt(args, "color_index", 0, int.MaxValue);

        var kingdom = EditLookup.RequireKingdom(world, kingdomId);
        // The range is the color library size, which is game state, so it is
        // checked here rather than in the schema. Checked before any change too.
        if (colorIndex.HasValue)
            ColorIndex.Require(colorIndex.Value, KingdomColorCount());
        // The game window skips a rename that would not change the trimmed name.
        if (name != null && MetaName.Changes(kingdom.name, name))
            KingdomRenamer.Rename(world, kingdom, name);
        if (colorIndex.HasValue)
            KingdomColorizer.SetColor(world, kingdom, colorIndex.Value);

        return MetaSummaryOf.Kingdom(kingdom.getID());
    }

    /// <summary>Number of swatches the kingdom customize window offers.</summary>
    private static int KingdomColorCount()
    {
        var library = global::AssetManager.kingdom_colors_library;
        return library?.list?.Count ?? 0;
    }

    /// <summary>
    /// The trimmed name, or null when the caller sent none. Read unbounded and
    /// checked after trimming, because the contract's 1..40 limit applies to the
    /// name, not the padding.
    /// </summary>
    private static string? ReadName(JObject args)
    {
        var raw = Args.OptionalStr(args, "name", int.MaxValue);
        if (raw == null)
            return null;
        return MetaName.Normalize(raw)
            ?? throw new ArgError("name",
                FormattableString.Invariant(
                    $"must be {MetaName.MinLength} to {MetaName.MaxLength} characters after trimming and contain no control characters"));
    }
}
