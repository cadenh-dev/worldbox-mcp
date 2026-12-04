using AiGodBridge.Core;
using AiGodBridge.Core.Kingdoms;

namespace AiGodBridge.Game.Kingdoms;

/// <summary>
/// Finds the kingdom or city <c>aigod_kingdom_set</c> and <c>aigod_city_set</c>
/// may edit. Both are CONTRACTS.md section 2.13 targets: living and civilized,
/// which the game offers in the kingdom and city windows.
/// </summary>
internal static class EditLookup
{
    public static global::Kingdom RequireKingdom(global::MapBox world, long kingdomId)
    {
        var kingdom = world.kingdoms.get(kingdomId);
        // Wild kingdoms (animals, bandits) live on kingdoms_wild and have no
        // customization window; their ids are not positive either.
        if (kingdom == null
            || !EditTarget.KingdomEditable(kingdomId, kingdom.isAlive(), kingdom.isCiv() && !kingdom.wild))
            throw ArgError.NotFound("kingdom", kingdomId);
        return kingdom;
    }

    public static global::City RequireCity(global::MapBox world, long cityId)
    {
        var city = world.cities.get(cityId);
        if (city == null || !EditTarget.CityEditable(cityId, city.isAlive()))
            throw ArgError.NotFound("city", cityId);
        return city;
    }
}
