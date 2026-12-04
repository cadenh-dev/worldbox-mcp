using System;
using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Core.Actors;
using AiGodBridge.Game;
using AiGodBridge.Game.Actors;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Actors;

/// <summary>
/// <c>aigod_actor_traits</c>: add and remove actor traits in one call. Every id is validated
/// against the trait catalog first, so an unknown id changes nothing. Removals run before
/// additions, and an add strips the trait's opposites and its <c>traits_to_remove</c>, as the
/// game's own trait editor does.
/// </summary>
[AiGodCommand]
internal sealed class ActorTraitsCommand : AiGodCommandBase
{
    private const int MaxTraitsPerCall = 32;
    private const int MaxTraitIdLength = 64;

    public override string Name => "aigod_actor_traits";

    public override string Description =>
        "Adds and/or removes actor traits. Every id is validated first: one unknown id rejects "
        + "the whole call and nothing changes. Removals run before additions, and an add strips "
        + "the traits the game lists as opposites. Returns the traits the actor has after the "
        + "call, the traits gained and lost, and the ids the game refused.";

    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("actor_id", 0, long.MaxValue)
        .StrList("add", MaxTraitIdLength, maxItems: MaxTraitsPerCall, required: false)
        .StrList("remove", MaxTraitIdLength, maxItems: MaxTraitsPerCall, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var actorId = Args.Long(args, "actor_id", 0, long.MaxValue);
        var add = Args.OptionalStrList(args, "add", MaxTraitIdLength, MaxTraitsPerCall)
            ?? Array.Empty<string>();
        var remove = Args.OptionalStrList(args, "remove", MaxTraitIdLength, MaxTraitsPerCall)
            ?? Array.Empty<string>();
        var actor = ActorLookup.Require(world, actorId);

        // Nothing changes until every id is known.
        var missing = UnknownAsset.FirstMissing("trait", Both(add, remove), ActorCatalog.ActorTraitIds());
        if (missing != null)
            AssetRejection.Throw(missing);

        var before = ActorMapper.TraitIds(actor);
        var plan = TraitPlan.Build(
            before, add, remove, TraitRulesReader.Lookup, TraitRulesReader.HasStrongMind(actor));

        var refused = new List<string>();
        foreach (var operation in plan.Operations)
        {
            if (operation.Op == TraitPlan.RemoveOperation)
            {
                // removeTrait is void: a trait the plan saw is gone afterwards either way.
                actor.removeTrait(operation.Id);
                continue;
            }

            // pRemoveOpposites: true, matching the trait editor.
            if (!actor.addTrait(operation.Id, true))
                refused.Add(operation.Id);
        }

        return TraitChangeResult.Build(before, ActorMapper.TraitIds(actor), refused).ToJson();
    }

    private static string[] Both(string[] add, string[] remove)
    {
        var ids = new string[add.Length + remove.Length];
        add.CopyTo(ids, 0);
        remove.CopyTo(ids, add.Length);
        return ids;
    }
}
