using System;
using AiGodBridge.Core;
using AiGodBridge.Core.Actors;
using AiGodBridge.Game.Actors;

namespace AiGodBridge.Game.Equipment;

/// <summary>
/// Puts items on actors and takes them off again much like the game's equipment editor.
/// Unlike the editor, equip force-replaces a cursed item and adds no divine_rune mod.
/// Called on the main thread only.
/// </summary>
internal static class ActorEquipmentEditor
{
    /// <summary>
    /// The game slot for one contract slot name. The names are the ones
    /// <see cref="EquipmentSlots"/> derives from the game's <c>EquipmentType</c> names, so this
    /// walk cannot disagree with what <c>aigod_items_list</c> reports.
    /// </summary>
    public static global::EquipmentType TypeOf(string slot)
    {
        foreach (global::EquipmentType type in Enum.GetValues(typeof(global::EquipmentType)))
        {
            if (string.Equals(EquipmentSlots.FromEnumName(type.ToString()), slot,
                    StringComparison.Ordinal))
                return type;
        }

        // SlotNames.Require already rejected every name that is not a reported slot.
        throw new ArgError("slot", "is not an equipment slot of this game build");
    }

    /// <summary>
    /// Create the item for this actor and put it in the slot of the asset's type.
    /// <c>ActorEquipment.setItem</c> takes the item already in that slot off first; the game's
    /// equipment editor adds an item the same way (<c>EquipmentEditor.addAugmentation</c>).
    /// </summary>
    public static void Equip(global::Actor actor, global::EquipmentAsset asset)
    {
        // Equipment exists only for actors whose asset uses items (animals have none). Refuse
        // before generateItem, so no orphan item is registered.
        if (!actor.canEditEquipment() || actor.equipment == null
            || !actor.asset.canEditItem(asset))
            throw new WorldRejection("GAME_REJECTED", $"actor {actor.getID()} cannot wear items");

        // The exact call the game makes for a newly crafted item: the item belongs to the
        // unit's kingdom and the unit is its creator.
        var item = global::World.world.items.generateItem(asset, actor.kingdom, actor.getName(), 1,
            actor);
        actor.equipment.setItem(item, actor);
    }

    /// <summary>
    /// Empty one slot. The equipment editor's remove path is
    /// <c>EquipmentEditor.removeAugmentation</c>: <c>takeAwayItem</c>, then refresh the stats.
    /// <c>takeAwayItem</c> does nothing to an empty slot, so an empty slot succeeds.
    /// </summary>
    public static void Unequip(global::Actor actor, global::EquipmentType type)
    {
        var equipment = actor.equipment;
        if (equipment == null)
            return;

        equipment.getSlot(type).takeAwayItem();
        actor.setStatsDirty();
    }
}
