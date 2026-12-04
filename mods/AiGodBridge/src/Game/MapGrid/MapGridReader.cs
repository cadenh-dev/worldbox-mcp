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
        global::Kingdom? lastOwner = null;
        string? lastId = null;
        string? KingdomId(global::WorldTile tile)
        {
            var kingdom = tile.zone?.getKingdomOnZone(OwnCityKingdom) as global::Kingdom;
            if (ReferenceEquals(kingdom, lastOwner))
                return lastId;
            lastOwner = kingdom;
            lastId = null;
            if (kingdom != null && !kingdom.wild && !kingdom.isNeutral() && kingdom.isAlive())
            {
                var id = kingdom.getID();
                if (id > 0)
                    lastId = id.ToString(CultureInfo.InvariantCulture);
            }
            return lastId;
        }

        Func<global::WorldTile, string?> landId = layer switch
        {
            "terrain" => tile => tile.main_type?.id ?? tile.Type?.id,
            "kingdom" => KingdomId,
            "biome" => BiomeId,
            _ => throw new ArgError("layer", "must be one of: terrain, kingdom, biome"),
        };
        string? IdAt(int x, int y)
        {
            var tile = world.GetTile(x, y);
            if (tile == null)
                return null;
            var ground = tile.main_type;
            if (ground != null && ground.ocean)
            {
                water.Add(ground.id);
                return ground.id;
            }
            return landId(tile);
        }

        var reduced = GridReducer.Reduce(
            width,
            height,
            cell,
            IdAt,
            water,
            GridReducer.ModeForSize(width, height));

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

    private static string? BiomeId(global::WorldTile tile)
    {
        // getBiome reads Type and throws when that type has not been set.
        if (tile.Type == null)
            return null;

        var id = tile.getBiome()?.id;
        return string.IsNullOrEmpty(id) ? null : id;
    }
}
