using System;
using System.Collections.Generic;

namespace AiGodBridge.Core.Actors;

/// <summary>
/// The trait kinds <c>aigod_traits_list</c> serves, and how a trait row is named and grouped.
/// The game keeps one asset library per kind, and each trait type has its own
/// <c>getLocaleID()</c> (for example <c>trait_strong</c>), so the plugin asks the asset for the
/// key instead of rebuilding it.
/// </summary>
public static class TraitKinds
{
    /// <summary>The <c>kind</c> values CONTRACTS.md section 2.3 allows, in contract order.</summary>
    public static readonly string[] All =
    {
        "actor", "culture", "religion", "kingdom", "clan", "language", "subspecies",
    };

    /// <summary>
    /// The trait's display name: the localized text when the game has it, else the id.
    /// <paramref name="lookup"/> returns null for a key the game does not know.
    /// </summary>
    public static string DisplayName(string traitId, string? localeKey, Func<string, string?> lookup)
    {
        if (!string.IsNullOrEmpty(localeKey))
        {
            var text = lookup(localeKey!);
            if (!string.IsNullOrEmpty(text))
                return text!;
        }

        return traitId;
    }

    /// <summary>
    /// The trait's group id, or the kind name when the asset has no group. A group is a
    /// category asset such as <c>physique</c>; the contract wants its id, not its label.
    /// </summary>
    public static string Group(string kind, string? groupId) =>
        string.IsNullOrEmpty(groupId) ? kind : groupId!;
}
