using AiGodBridge.Core;
using AiGodBridge.Core.MetaObjects;
using AiGodBridge.Game;
using AiGodBridge.Game.MetaObjects;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.MetaObjects;

[AiGodCommand]
internal sealed class FamilyTreeCommand : AiGodCommandBase
{
    public override string Name => "aigod_family_tree";

    public override string Description =>
        "Walks up through an actor's parents and down through living children. Stops at the generation limits or 200 people. Covers living relatives only: a dead actor is removed from the game's unit list and its id can be reused, so the tree cannot include one.";

    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Long("actor_id", 0, long.MaxValue)
        .Int("up", 0, 6, required: false)
        .Int("down", 0, 4, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var actorId = Args.Long(args, "actor_id", 0, long.MaxValue);
        var up = Args.Int(args, "up", 0, 6, 3);
        var down = Args.Int(args, "down", 0, 4, 2);
        var walk = TreeWalker.Walk(new UnitFamilySource(world), actorId, up, down);
        if (!walk.Found)
            throw ArgError.NotFound("actor", actorId);
        return MetaResults.Family(walk.Nodes, walk.Edges);
    }
}
