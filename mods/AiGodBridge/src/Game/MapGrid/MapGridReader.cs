using System;
using System.Collections.Generic;
using System.Globalization;
using AiGodBridge.Core;
using AiGodBridge.Core.MapGrid;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.MapGrid;

/// <summary>Reads one map layer and reduces it to the contract grid.</summary>
internal static class MapGridReader
{
    // Option 0 is the city that owns the zone. The returned object is that city's kingdom.
    private const int OwnCityKingdom = 0;

    internal static JObject Read(global::MapBox world, string layer, int cell)
    {
        var width = global::MapBox.width;
        var height = global::MapBox.height;
        var water = new HashSet<string>(StringComparer.Ordinal);
        var reduced = GridReducer.Reduce(
            width,
            height,
            cell,
            (x, y) => IdAt(world, layer, x, y, water),
            water);

        var rows = new JArray();
        foreach (var row in reduced.Rows)
            rows.Add(row);

        var legend = new JObject();
        foreach (var glyph in GridReducer.Glyphs)
        {
            if (reduced.Legend.TryGetValue(glyph, out var id))
                legend[glyph.ToString(CultureInfo.InvariantCulture)] = id;
        }

        return new JObject
        {
            ["width"] = width,
            ["height"] = height,
            ["cell"] = cell,
            ["rows"] = rows,
            ["legend"] = legend,
        };
    }

    private static string? IdAt(global::MapBox world, string layer, int x, int y, ISet<string> water)
    {
        var tile = world.GetTile(x, y);
        if (tile == null)
            return null;

        switch (layer)
        {
            case "terrain":
                return TerrainId(tile, water);
            case "kingdom":
                return KingdomId(tile);
            case "biome":
                return BiomeId(tile);
            default:
                throw new ArgError("layer", "must be one of: terrain, kingdom, biome");
        }
    }

    private static string? TerrainId(global::WorldTile tile, ISet<string> water)
    {
        global::TileTypeBase? ground = tile.main_type != null ? tile.main_type : tile.Type;
        if (ground == null || string.IsNullOrEmpty(ground.id))
            return null;
        if (ground.ocean)
            water.Add(ground.id);
        return ground.id;
    }

    private static string? KingdomId(global::WorldTile tile)
    {
        var zone = tile.zone;
        if (zone == null)
            return null;

        var owner = zone.getKingdomOnZone(OwnCityKingdom);
        if (owner == null || !owner.isAlive())
            return null;

        return owner.getID().ToString(CultureInfo.InvariantCulture);
    }

    private static string? BiomeId(global::WorldTile tile)
    {
        // getBiome reads Type and throws when that type has not been set.
        if (tile.Type == null)
            return null;

        var id = tile.getBiome()?.id;
        return string.IsNullOrEmpty(id) ? null : id;
    }
}
