using AiGodBridge.Core;
using AiGodBridge.Core.Actors;
using AiGodBridge.Core.Equipment;
using AiGodBridge.Game;
using AiGodBridge.Game.Actors;
using AiGodBridge.Game.Equipment;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Equipment;

/// <summary>
/// <c>aigod_actor_unequip</c>: empty one equipment slot of an actor. Emptying a slot the actor
/// already has empty succeeds and changes nothing. Returns the actor's equipment after the
/// call.
/// </summary>
[AiGodCommand]
internal sealed class ActorUnequipCommand : AiGodCommandBase
{
    private const int MaxSlotNameLength = 32;

    public override string Name => "aigod_actor_unequip";

    public override string Description =>
        "Takes the item out of one equipment slot of an actor. slot is one of the slot names "
        + "aigod_items_list and aigod_actor_get report (weapon, helmet, armor, boots, ring, "
        + "amulet); any other value is rejected with the list. Emptying an empty slot succeeds "
        + "and changes nothing. Returns the actor's equipment after the change, in the "
        + "aigod_actor_get order.";

    // Changes the world, so it is an action, not a read.
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("actor_id", 0, long.MaxValue)
        .Enum("slot", EquipmentSlots.All)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var actorId = Args.Long(args, "actor_id", 0, long.MaxValue);
        var slot = SlotNames.Require(Args.Str(args, "slot", MaxSlotNameLength), EquipmentSlots.All);

        var actor = ActorLookup.Require(world, actorId);
        ActorEquipmentEditor.Unequip(actor, ActorEquipmentEditor.TypeOf(slot));
        return EquipmentResult.ToJson(ActorMapper.ToDetail(actor).Equipment);
    }
}
