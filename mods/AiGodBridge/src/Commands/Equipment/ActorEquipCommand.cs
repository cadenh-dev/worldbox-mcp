using AiGodBridge.Core;
using AiGodBridge.Core.Equipment;
using AiGodBridge.Game;
using AiGodBridge.Game.Actors;
using AiGodBridge.Game.Equipment;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Equipment;

/// <summary>
/// <c>aigod_actor_equip</c>: give an actor a newly generated item of an equipment asset. The
/// item goes in the slot of the asset's type and replaces what the actor wore there, as an
/// edit in the game's equipment editor does. Returns the actor's equipment after the change.
/// </summary>
[AiGodCommand]
internal sealed class ActorEquipCommand : AiGodCommandBase
{
    private const int MaxAssetIdLength = 64;

    public override string Name => "aigod_actor_equip";

    public override string Description =>
        "Gives an actor a new item made from an equipment asset. item_id is one of "
        + "aigod_items_list; the item goes in the slot of the asset's type and replaces the item "
        + "the actor wore there, the way the game's equipment editor does. The unit's stats "
        + "refresh. WorldBox has no material variants: a material "
        + "asset is a separate item id, so 'material' rejects every value. Returns the actor's "
        + "equipment after the change, in the aigod_actor_get order.";

    // Changes the world, so it is an action, not a read.
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("actor_id", 0, long.MaxValue)
        .Str("item_id", MaxAssetIdLength, minLength: 1)
        .Str("material", MaxAssetIdLength, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var actorId = Args.Long(args, "actor_id", 0, long.MaxValue);
        var itemId = Args.Str(args, "item_id", MaxAssetIdLength, minLen: 1);
        // Validate every argument before the first change, so a bad call never half-applies.
        MaterialArg.RejectIfGiven(Args.OptionalStr(args, "material", MaxAssetIdLength));

        var actor = ActorLookup.Require(world, actorId);
        var asset = ItemLookup.Require(itemId);

        ActorEquipmentEditor.Equip(actor, asset);
        return EquipmentResult.ToJson(ActorMapper.ToDetail(actor).Equipment);
    }
}
