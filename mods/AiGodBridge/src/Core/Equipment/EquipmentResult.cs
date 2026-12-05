using System.Collections.Generic;
using AiGodBridge.Core.Actors;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Equipment;

/// <summary>
/// The result of <c>aigod_actor_equip</c> and <c>aigod_actor_unequip</c>:
/// <c>{equipment: [{slot, item_id, name}]}</c> of CONTRACTS.md section 2.3.
/// </summary>
/// <remarks>
/// The rows are g02's <see cref="EquipmentEntry"/> values, in the order
/// <see cref="ActorDetail.Equipment"/> holds them, so both commands and
/// <c>aigod_actor_get</c> report the equipment the same way.
/// </remarks>
public static class EquipmentResult
{
    /// <summary>
    /// Build the result from the actor's equipment after the change. Emits every contract
    /// key, and an empty array for an actor that wears nothing.
    /// </summary>
    public static JObject ToJson(IEnumerable<EquipmentEntry> equipment)
    {
        var rows = new JArray();
        foreach (var entry in equipment)
            rows.Add(entry.ToJson());
        return new JObject { ["equipment"] = rows };
    }
}
