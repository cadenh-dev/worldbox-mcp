using System.Collections.Generic;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Actors;

/// <summary>One worn item: the slot name, the item asset id and the item's display name.</summary>
public sealed class EquipmentEntry
{
    public EquipmentEntry(string slot, string itemId, string name)
    {
        Slot = slot;
        ItemId = itemId;
        Name = name;
    }

    public string Slot { get; }
    public string ItemId { get; }
    public string Name { get; }

    public JObject ToJson() => new()
    {
        ["slot"] = Slot,
        ["item_id"] = ItemId,
        ["name"] = Name,
    };
}

/// <summary>
/// One actor in full, the <c>ActorDetail</c> shape of CONTRACTS.md section 2.3.
/// <see cref="ToJson"/> emits every contract key, with an explicit null for no value.
/// </summary>
public sealed class ActorDetail
{
    public long Id { get; set; }
    public string Name { get; set; } = "";
    public string SpeciesId { get; set; } = "";
    public bool Alive { get; set; }
    public int X { get; set; }
    public int Y { get; set; }
    public int Age { get; set; }
    public int Level { get; set; }
    public int Health { get; set; }
    public int MaxHealth { get; set; }
    public int Kills { get; set; }
    public long? KingdomId { get; set; }
    public long? CityId { get; set; }
    public long? ClanId { get; set; }
    public long? FamilyId { get; set; }
    public long? CultureId { get; set; }
    public long? ReligionId { get; set; }
    public long? LanguageId { get; set; }
    public List<long> ParentIds { get; } = new();
    public bool IsKing { get; set; }
    public bool IsCityLeader { get; set; }
    public bool IsFavorite { get; set; }
    public List<string> Traits { get; } = new();
    public List<EquipmentEntry> Equipment { get; } = new();

    public JObject ToJson() => new()
    {
        ["id"] = Id,
        ["name"] = Name,
        ["species_id"] = SpeciesId,
        ["alive"] = Alive,
        ["x"] = X,
        ["y"] = Y,
        ["age"] = Age,
        ["level"] = Level,
        ["health"] = Health,
        ["max_health"] = MaxHealth,
        ["kills"] = Kills,
        ["kingdom_id"] = Optional(KingdomId),
        ["city_id"] = Optional(CityId),
        ["clan_id"] = Optional(ClanId),
        ["family_id"] = Optional(FamilyId),
        ["culture_id"] = Optional(CultureId),
        ["religion_id"] = Optional(ReligionId),
        ["language_id"] = Optional(LanguageId),
        ["parent_ids"] = new JArray(ParentIds),
        ["is_king"] = IsKing,
        ["is_city_leader"] = IsCityLeader,
        ["is_favorite"] = IsFavorite,
        ["traits"] = new JArray(Traits),
        ["equipment"] = new JArray(EquipmentOf()),
    };

    private JArray EquipmentOf()
    {
        var array = new JArray();
        foreach (var entry in Equipment)
            array.Add(entry.ToJson());
        return array;
    }

    private static JToken Optional(long? value) =>
        value.HasValue ? new JValue(value.Value) : JValue.CreateNull();
}
