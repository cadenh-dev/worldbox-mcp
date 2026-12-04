using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Core.Diplomacy;
using WorldBoxBridge.Commands.Action;

namespace AiGodBridge.Game.Diplomacy
{
    internal static class DiplomacyWorld
    {
        public static global::MapBox Require() => WorldGuard.RequireWorld();

        public static void Reject(string? problem)
        {
            if (problem != null)
                throw new WorldRejection("GAME_REJECTED", problem);
        }

        public static global::Kingdom Kingdom(global::MapBox world, long id)
        {
            var kingdom = world.kingdoms.get(id) ?? world.kingdoms_wild.get(id);
            if (kingdom == null || !kingdom.isAlive())
                throw ArgError.NotFound("kingdom", id);
            return kingdom;
        }

        public static KingdomCheck Check(global::MapBox world, global::Kingdom kingdom) =>
            new(kingdom.id, kingdom.wild || world.kingdoms_wild.get(kingdom.id) != null,
                kingdom.isAlive(), kingdom.hasAlliance());

        public static global::City City(global::MapBox world, long id)
        {
            var city = world.cities.get(id);
            if (city == null)
                throw ArgError.NotFound("city", id);
            return city;
        }

        public static global::War War(global::MapBox world, long id)
        {
            var war = world.wars.get(id);
            if (war == null)
                throw ArgError.NotFound("war", id);
            return war;
        }

        public static global::Alliance Alliance(global::MapBox world, long id)
        {
            var alliance = world.alliances.get(id);
            if (alliance == null || !alliance.isAlive())
                throw ArgError.NotFound("alliance", id);
            return alliance;
        }

        public static global::WarTypeAsset WarType(string typeId)
        {
            var library = global::AssetManager.war_types_library;
            var asset = library?.get(typeId);
            if (asset != null)
                return asset;

            var known = new List<string>();
            if (library != null)
            {
                foreach (var item in library.list)
                {
                    if (item != null && !string.IsNullOrEmpty(item.id))
                        known.Add(item.id);
                }
            }

            var suggestions = DiplomacyRules.Suggestions(typeId, known);
            throw new BridgeRejectionException(
                "UNKNOWN_ASSET",
                DiplomacyRules.UnknownMessage("war type", typeId),
                suggestions.Count > 0 ? suggestions : null);
        }

        public static bool AlreadyAtWar(global::MapBox world, long left, long right)
        {
            var sides = new List<WarSides>();
            foreach (var war in world.wars.getActiveWars())
                sides.Add(new WarSides(Ids(war.getAttackers()), Ids(war.getDefenders())));
            return DiplomacyRules.AlreadyAtWar(left, right, sides);
        }

        public static long[] Ids(IEnumerable<global::Kingdom> kingdoms)
        {
            var ids = new List<long>();
            foreach (var kingdom in kingdoms)
            {
                if (kingdom != null)
                    ids.Add(kingdom.id);
            }

            ids.Sort();
            return ids.ToArray();
        }
    }
}
