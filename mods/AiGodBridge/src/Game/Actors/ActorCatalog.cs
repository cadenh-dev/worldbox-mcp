using System.Collections.Generic;
using AiGodBridge.Core.Actors;

namespace AiGodBridge.Game.Actors;

/// <summary>
/// The trait and item asset libraries, read on the main thread. Kept apart from the
/// commands so the same reads serve the trait list, the item list and the unknown-asset
/// suggestions.
/// </summary>
internal static class ActorCatalog
{
    /// <summary>The ids of every actor trait the game knows, for suggestions.</summary>
    public static IReadOnlyList<string> ActorTraitIds() => Ids(global::AssetManager.traits.list);

    /// <summary>
    /// The <c>aigod_traits_list</c> rows for one contract kind, sorted by id. Each trait
    /// type has its own library, so the library follows the requested kind. The caller
    /// validates the kind against <c>TraitKinds.All</c> before this runs.
    /// </summary>
    public static List<TraitInfo> Traits(string kind)
    {
        var rows = new List<TraitInfo>();
        switch (kind)
        {
            case "actor":
                Add(rows, kind, global::AssetManager.traits.list);
                break;
            case "culture":
                Add(rows, kind, global::AssetManager.culture_traits.list);
                break;
            case "religion":
                Add(rows, kind, global::AssetManager.religion_traits.list);
                break;
            case "kingdom":
                Add(rows, kind, global::AssetManager.kingdoms_traits.list);
                break;
            case "clan":
                Add(rows, kind, global::AssetManager.clan_traits.list);
                break;
            case "language":
                Add(rows, kind, global::AssetManager.language_traits.list);
                break;
            case "subspecies":
                Add(rows, kind, global::AssetManager.subspecies_traits.list);
                break;
        }

        rows.Sort((left, right) => string.CompareOrdinal(left.Id, right.Id));
        return rows;
    }

    /// <summary>The <c>aigod_items_list</c> rows for every equipment asset, sorted by id.</summary>
    public static List<ItemInfo> Items()
    {
        var rows = new List<ItemInfo>();
        var items = global::AssetManager.items.list;
        for (var i = 0; i < items.Count; i++)
        {
            var item = items[i];
            if (item == null || !item.show_in_meta_editor || string.IsNullOrEmpty(item.id))
                continue;
            rows.Add(new ItemInfo(
                item.id!,
                EquipmentSlots.FromEnumName(item.equipment_type.ToString()),
                ItemName(item)));
        }

        rows.Sort((left, right) => string.CompareOrdinal(left.Id, right.Id));
        return rows;
    }

    private static void Add<T>(List<TraitInfo> rows, string kind, List<T> traits)
        where T : global::BaseTrait<T>
    {
        for (var i = 0; i < traits.Count; i++)
        {
            var trait = traits[i];
            if (trait == null || string.IsNullOrEmpty(trait.id))
                continue;
            var id = trait.id!;
            rows.Add(new TraitInfo(
                id,
                TraitKinds.Group(kind, trait.group_id),
                TraitKinds.DisplayName(id, trait.getLocaleID(), Locale)));
        }
    }

    private static IReadOnlyList<string> Ids<T>(List<T> assets)
        where T : global::Asset
    {
        var ids = new List<string>(assets.Count);
        for (var i = 0; i < assets.Count; i++)
        {
            var id = assets[i]?.id;
            if (!string.IsNullOrEmpty(id))
                ids.Add(id!);
        }

        return ids;
    }

    /// <summary>
    /// The item's name: the localized title the item tooltip uses, without the material
    /// prefix. Falls back to the id for assets that have no locale, such as <c>base_attack</c>.
    /// </summary>
    private static string ItemName(global::EquipmentAsset item)
    {
        var key = item.getLocaleID();
        if (!string.IsNullOrEmpty(key) && Locale(key!) is { } text && !string.IsNullOrEmpty(text))
            return text!;
        return item.id ?? "unknown";
    }

    /// <summary>
    /// A localized string, or null when the game does not have the key. Never calls
    /// <c>LocalizedTextManager.getText</c> for an unknown key: that logs an error and writes
    /// a missing-locale file.
    /// </summary>
    private static string? Locale(string key) =>
        global::LocalizedTextManager.stringExists(key)
            ? global::LocalizedTextManager.getText(key)
            : null;
}
