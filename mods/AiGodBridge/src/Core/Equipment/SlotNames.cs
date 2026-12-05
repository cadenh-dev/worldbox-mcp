using System;
using System.Collections.Generic;
using AiGodBridge.Core.Actors;

namespace AiGodBridge.Core.Equipment;

/// <summary>
/// The <c>slot</c> argument of <c>aigod_actor_unequip</c>: it must be one of the slot names
/// the bridge reports, and a rejection lists every name so the caller can fix the call.
/// </summary>
/// <remarks>
/// The names come from <see cref="EquipmentSlots"/>, so they are the same strings
/// <c>aigod_items_list</c> and <c>aigod_actor_get.equipment</c> use.
/// </remarks>
public static class SlotNames
{
    /// <summary>
    /// The slot name, unchanged, or <c>BAD_ARGS</c> listing <paramref name="known"/>. The caller
    /// passes the slot names it reports, so the error and the reports cannot drift apart. A
    /// missing or empty slot is rejected the same way.
    /// </summary>
    public static string Require(string? requested, IReadOnlyList<string> known)
    {
        if (!string.IsNullOrEmpty(requested))
        {
            for (var i = 0; i < known.Count; i++)
            {
                if (string.Equals(known[i], requested, StringComparison.Ordinal))
                    return requested!;
            }
        }

        throw new ArgError("slot", $"must be one of: {string.Join(", ", known)}");
    }
}
