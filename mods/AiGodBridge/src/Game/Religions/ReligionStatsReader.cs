using System.Collections.Generic;
using System.Linq;
using AiGodBridge.Core.Religions;
using AiGodBridge.Game.MetaObjects;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.Religions;

internal static class ReligionStatsReader
{
    public static JObject Read(global::MapBox world, long? religionId, int limit, int offset) =>
        ReligionStats.Build(
            ReligionFacts(world.religions),
            world.cities.Select(CityReligionId),
            world.kingdoms.Select(KingdomReligionId),
            TempleFacts(world.buildings),
            religionId,
            limit,
            offset);

    private static IEnumerable<(long Id, string? Name, string? ColorHex, int Followers)> ReligionFacts(
        IEnumerable<global::Religion> religions)
    {
        foreach (var religion in religions)
        {
            if (religion != null && religion.isAlive())
                yield return (religion.getID(), religion.name, MetaFormatting.TryColor(() => religion.getColor()),
                    religion.countUnits());
        }
    }

    private static long? CityReligionId(global::City? city) =>
        city != null && city.isAlive() ? MetaFormatting.LiveId(city.getReligion()) : null;

    private static long? KingdomReligionId(global::Kingdom? kingdom) =>
        kingdom != null && kingdom.isAlive() ? MetaFormatting.LiveId(kingdom.getReligion()) : null;

    private static IEnumerable<(long? ReligionId, bool Standing, bool UnderConstruction)> TempleFacts(
        IEnumerable<global::Building> buildings)
    {
        foreach (var building in buildings)
        {
            if (building != null && building.asset?.type == "type_temple")
                yield return (CityReligionId(building.getCity()), building.isAlive() && building.isNormal(),
                    building.isUnderConstruction());
        }
    }
}
