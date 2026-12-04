using AiGodBridge.Core;
using AiGodBridge.Core.Actors;
using AiGodBridge.Game;
using AiGodBridge.Game.Actors;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Actors;

/// <summary>
/// <c>aigod_traits_list</c>: one trait kind's catalog. Works without a world because the
/// asset libraries load with the game, not with a world.
/// </summary>
[AiGodCommand]
internal sealed class TraitsListCommand : AiGodCommandBase
{
    public override string Name => "aigod_traits_list";

    public override string Description =>
        "Lists every trait of one kind (actor, culture, religion, kingdom, clan, language, "
        + "subspecies) as id, group and display name. No world needed. Feed actor trait ids to "
        + "aigod_actor_traits.";

    // Reads catalogs; nothing about the world changes.
    public override CommandCategory Category => CommandCategory.Discovery;

    public override JObject Schema => new SchemaBuilder()
        .Enum("kind", TraitKinds.All)
        .Build();

    public override object Execute(JObject args)
    {
        var kind = Args.Enum(args, "kind", TraitKinds.All);
        return TraitCatalog.ToJson(ActorCatalog.Traits(kind));
    }
}
