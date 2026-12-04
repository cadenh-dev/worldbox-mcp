using System.Collections.Generic;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.Diplomacy
{
    internal static class DiplomacyJson
    {
        public static JObject War(global::War war) => new()
        {
            ["id"] = war.id,
            ["name"] = Text(war.name),
            ["type_id"] = Text(war.getAsset()?.id),
            ["attackers"] = Ids(war.getAttackers()),
            ["defenders"] = Ids(war.getDefenders()),
            ["started_year"] = war.getYearStarted(),
        };

        public static JObject Alliance(global::Alliance alliance) => new()
        {
            ["id"] = alliance.id,
            ["name"] = Text(alliance.name),
            ["kingdom_ids"] = Longs(DiplomacyWorld.Ids(alliance.kingdoms_list)),
        };

        public static JToken Text(string? value) =>
            string.IsNullOrEmpty(value) ? JValue.CreateNull() : new JValue(value);

        public static JToken Id(long? id) =>
            id is long value ? new JValue(value) : JValue.CreateNull();

        public static JArray Longs(IEnumerable<long> ids)
        {
            var array = new JArray();
            foreach (var id in ids)
                array.Add(id);
            return array;
        }

        private static JArray Ids(IEnumerable<global::Kingdom> kingdoms) =>
            Longs(DiplomacyWorld.Ids(kingdoms));
    }
}
