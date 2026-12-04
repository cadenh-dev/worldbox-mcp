using System;
using AiGodBridge.Core;
using AiGodBridge.Core.Actors;
using AiGodBridge.Game;
using AiGodBridge.Game.Actors;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Actors;

/// <summary>
/// <c>aigod_actor_set</c>: rename an actor, toggle its favorite flag, or both. Omitted
/// arguments leave that field alone. Returns the whole actor after the change.
/// </summary>
[AiGodCommand]
internal sealed class ActorSetCommand : AiGodCommandBase
{
    public override string Name => "aigod_actor_set";

    public override string Description =>
        "Changes an actor's name (1 to 40 characters after trimming) and/or its favorite flag. "
        + "Omitted arguments are left alone. Returns the actor after the change. The favorite "
        + "flag is the same one the unit window's star sets.";

    // Changes the world, so it is an action, not a read.
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("actor_id", 0, long.MaxValue)
        .Str("name", ActorName.MaxLength, required: false, minLength: ActorName.MinLength)
        .Bool("favorite", required: false)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var actorId = Args.Long(args, "actor_id", 0, long.MaxValue);
        // Validate every argument before the first change, so a bad name never half-applies.
        var name = ReadName(args);
        var favorite = Args.OptionalBool(args, "favorite");

        var actor = ActorLookup.Require(world, actorId);
        if (name != null)
            ActorLookup.Rename(world, actor, name);
        if (favorite.HasValue)
            ActorLookup.SetFavorite(actor, favorite.Value);

        return ActorMapper.ToDetail(actor).ToJson();
    }

    /// <summary>
    /// The trimmed name, or null when the caller sent none. Read unbounded and checked after
    /// trimming, because the contract's 1..40 limit applies to the name, not the padding.
    /// </summary>
    private static string? ReadName(JObject args)
    {
        var raw = Args.OptionalStr(args, "name", int.MaxValue);
        if (raw == null)
            return null;
        return ActorName.Normalize(raw)
            ?? throw new ArgError("name",
                FormattableString.Invariant(
                    $"must be {ActorName.MinLength} to {ActorName.MaxLength} characters after trimming and contain no control characters"));
    }
}
