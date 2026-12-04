using System.Collections.Generic;
using AiGodBridge.Core.Actors;
using AiGodBridge.Game.Actors;

namespace AiGodBridge.Game.Equipment;

/// <summary>
/// The item assets <c>aigod_actor_equip</c> accepts: the ones <c>aigod_items_list</c> lists,
/// which are the ones the game's equipment editor offers (<c>show_in_meta_editor</c>).
/// </summary>
internal static class ItemLookup
{
    /// <summary>
    /// The equipment asset behind one item id, or an <c>UNKNOWN_ASSET</c> rejection with
    /// suggestions from the same catalog. Called on the main thread only.
    /// </summary>
    public static global::EquipmentAsset Require(string itemId)
    {
        var asset = global::AssetManager.items.getSimple(itemId);
        if (asset == null || !asset.show_in_meta_editor)
            AssetRejection.Throw(UnknownAsset.For("item", itemId, EditorItemIds()));
        return asset!;
    }

    /// <summary>The ids of every item the equipment editor offers, sorted, for suggestions.</summary>
    private static IReadOnlyList<string> EditorItemIds()
    {
        var rows = ActorCatalog.Items();
        var ids = new List<string>(rows.Count);
        foreach (var row in rows)
            ids.Add(row.Id);
        return ids;
    }
}
