using System;
using System.Collections.Generic;

namespace AiGodBridge.Core.Actors;

/// <summary>
/// The equipment slot names the bridge reports. They are the game's <c>EquipmentType</c>
/// names in lowercase, so <c>aigod_items_list</c>, <c>aigod_actor_get</c> and the g03
/// equip commands all use the same strings.
/// </summary>
public static class EquipmentSlots
{
    /// <summary>Every slot, in the game's <c>EquipmentType</c> declaration order.</summary>
    public static readonly string[] All =
    {
        "weapon", "helmet", "armor", "boots", "ring", "amulet",
    };

    /// <summary>
    /// The contract name for a game <c>EquipmentType</c> name, or the lowercased name when
    /// it is not in <see cref="All"/> (a future game build added a slot).
    /// </summary>
    public static string FromEnumName(string? enumName) =>
        string.IsNullOrEmpty(enumName) ? "unknown" : enumName!.ToLowerInvariant();

    /// <summary>True when the name is a slot <see cref="All"/> lists.</summary>
    public static bool IsKnown(string? slot) =>
        slot != null && Array.IndexOf(All, slot) >= 0;

    /// <summary>The known slots, for an error message.</summary>
    public static IReadOnlyList<string> Known() => All;
}
