using System;
using AiGodBridge.Core.Kingdoms;

namespace AiGodBridge.Game.Kingdoms;

/// <summary>
/// Recolors a kingdom the way <c>GenericCustomizeWindow</c> does when the player
/// clicks a color swatch: the swatch index becomes <c>KingdomData.color_id</c>
/// (the asset's <c>color_set</c>), then <c>BannerGeneric.updateColor</c> runs,
/// which recolors every building (<c>Kingdom.updateColor</c>) and drops the
/// cached color so banners and nameplates redraw. The border and zone layers are
/// marked dirty afterwards, as <c>MetaCustomizationAsset.on_new_color</c> does.
/// </summary>
internal static class KingdomColorizer
{
    public static void SetColor(global::MapBox world, global::Kingdom kingdom, int colorIndex)
    {
        var library = global::AssetManager.kingdom_colors_library;
        // The window builds one swatch per library entry, so the library size is
        // the valid range of color_index.
        ColorIndex.Require(colorIndex, library?.list?.Count ?? 0);

        var previousId = kingdom.data.color_id;
        // The window's banner is always loaded, so the cached color holds the
        // current one; warm the same cache so updateColor compares old with new.
        WarmCachedColor(kingdom);

        // color_set of the kingdom customization asset.
        kingdom.data.setColorID(colorIndex);
        // BannerGeneric.updateColor: recolor the buildings, clear the cache.
        var recolored = kingdom.updateColor(library!.list[colorIndex]);

        if (recolored || previousId != colorIndex)
            world.zone_calculator?.dirtyAndClear();
    }

    /// <summary>
    /// Fill <c>MetaObject._cached_color</c> with the color of the current id. A
    /// saved id outside the library throws in the game; skip the warm-up then and
    /// let <c>updateColor</c> report the change with no cache to compare.
    /// </summary>
    private static void WarmCachedColor(global::Kingdom kingdom)
    {
        try
        {
            kingdom.getColor();
        }
        catch (Exception error) when (error is NullReferenceException
            or IndexOutOfRangeException
            or ArgumentOutOfRangeException
            or NotImplementedException)
        {
            // A damaged color id is repaired by the setColorID below.
        }
    }
}
