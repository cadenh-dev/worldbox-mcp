using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Actors;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Actors;

[AiGodCommand]
internal sealed class ActorGetCommand : AiGodCommandBase
{
    public override string Name => "aigod_actor_get";

    public override string Description =>
        "Reads one actor in full: name, species, position, age, level, health, kills, linked "
        + "kingdom/city/clan/family/culture/religion/language, parents, king and city-leader "
        + "flags, favorite flag, traits and worn equipment.";

    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Long("actor_id", 0, long.MaxValue)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var actorId = Args.Long(args, "actor_id", 0, long.MaxValue);
        var actor = ActorLookup.Require(world, actorId);
        return ActorMapper.ToDetail(actor).ToJson();
    }
}
