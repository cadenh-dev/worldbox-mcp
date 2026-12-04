using System;
using System.Collections.Generic;
using AiGodBridge.Core.Actors;

namespace AiGodBridge.Game.Actors;

/// <summary>
/// Reads every <c>ActorDetail</c> field of CONTRACTS.md section 2.3 from one game
/// <c>Actor</c>. Called on the main thread only.
/// </summary>
internal static class ActorMapper
{
    /// <summary>
    /// Build the detail for one actor. Fields the game does not expose stay at their
    /// default: <see cref="ActorDetail"/> emits an explicit null for every empty id.
    /// </summary>
    public static ActorDetail ToDetail(global::Actor actor)
    {
        var data = actor.data;
        var detail = new ActorDetail
        {
            Id = actor.getID(),
            Name = string.IsNullOrEmpty(data.name) ? actor.getName() ?? "" : data.name,
            SpeciesId = actor.asset?.id ?? data.asset_id ?? "",
            Alive = actor.isAlive(),
            X = actor.current_tile?.x ?? data.x,
            Y = actor.current_tile?.y ?? data.y,
            Age = actor.getAge(),
            Level = actor.level,
            Health = actor.getHealth(),
            MaxHealth = actor.getMaxHealth(),
            Kills = data.kills,
            KingdomId = actor.kingdom?.wild == true ? null : IdOf(actor.kingdom),
            CityId = IdOf(actor.city),
            ClanId = IdOf(actor.clan),
            FamilyId = IdOf(actor.family),
            CultureId = IdOf(actor.culture),
            ReligionId = IdOf(actor.religion),
            LanguageId = IdOf(actor.language),
            IsKing = actor.isKing(),
            IsCityLeader = actor.isCityLeader(),
            IsFavorite = actor.isFavorite(),
        };

        if (data.parent_id_1.hasValue())
            detail.ParentIds.Add(data.parent_id_1);
        if (data.parent_id_2.hasValue())
            detail.ParentIds.Add(data.parent_id_2);

        detail.Traits.AddRange(TraitIds(actor));
        AddEquipment(actor, detail);
        return detail;
    }

    /// <summary>The trait ids of one actor, sorted. Used to diff a trait change.</summary>
    public static List<string> TraitIds(global::Actor actor)
    {
        var ids = new List<string>();
        foreach (var trait in actor.getTraits())
        {
            if (trait != null && !string.IsNullOrEmpty(trait.id))
                ids.Add(trait.id!);
        }

        ids.Sort(StringComparer.Ordinal);
        return ids;
    }

    /// <summary>One entry per non-empty equipment slot.</summary>
    private static void AddEquipment(global::Actor actor, ActorDetail detail)
    {
        if (actor.equipment == null)
            return;

        foreach (var slot in actor.equipment)
        {
            if (slot == null || slot.isEmpty())
                continue;
            var item = slot.getItem();
            var itemId = item?.getAsset()?.id;
            if (string.IsNullOrEmpty(itemId))
                continue;
            detail.Equipment.Add(new EquipmentEntry(
                EquipmentSlots.FromEnumName(slot.type.ToString()),
                itemId!,
                item!.getName() ?? itemId!));
        }
    }

    /// <summary>An object's id, or null when the link is empty (<c>-1</c> means none).</summary>
    private static long? IdOf(global::NanoObject? linked)
    {
        if (linked == null)
            return null;
        var id = linked.getID();
        return id.hasValue() ? id : null;
    }
}
