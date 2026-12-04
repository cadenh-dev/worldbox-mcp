using System;
using AiGodBridge.Core;
using AiGodBridge.Core.Kingdoms;
using AiGodBridge.Game;
using AiGodBridge.Game.Kingdoms;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Kingdoms;

/// <summary>
/// <c>aigod_city_set</c>: rename a city. Returns the city's <c>MetaSummary</c>
/// after the change.
/// </summary>
[AiGodCommand]
internal sealed class CitySetCommand : AiGodCommandBase
{
    public override string Name => "aigod_city_set";

    public override string Description =>
        "Renames a city (1 to 40 characters after trimming) the way the city window does. "
        + "Updates the cached city name in books, religions and the other meta objects that "
        + "record where they were founded. Returns the city summary after the change.";

    // Changes the world, so it is an action, not a read.
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("city_id", 0, long.MaxValue)
        .Str("name", MetaName.MaxLength, required: false, minLength: MetaName.MinLength)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var cityId = Args.Long(args, "city_id", 0, long.MaxValue);
        // Validate the name before the first change, so a bad name never half-applies.
        var name = ReadName(args);

        var city = EditLookup.RequireCity(world, cityId);
        // The game window skips a rename that would not change the trimmed name.
        if (name != null && MetaName.Changes(city.name, name))
            CityRenamer.Rename(world, city, name);

        return MetaSummaryOf.City(city.getID());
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
