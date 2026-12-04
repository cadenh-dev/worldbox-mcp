using AiGodBridge.Core;
using AiGodBridge.Core.Diplomacy;
using AiGodBridge.Game;
using AiGodBridge.Game.Diplomacy;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Diplomacy
{
    [AiGodCommand]
    internal sealed class CityRebelCommand : AiGodCommandBase
    {
        public override string Name => "aigod_city_rebel";
        public override string Description =>
            "Starts a rebellion for a city's leader. The new kingdom id is set when the game creates it in this call.";
        public override CommandCategory Category => CommandCategory.Action;
        public override JObject Schema => new SchemaBuilder()
            .Long("city_id", 1, long.MaxValue)
            .Build();

        public override object Execute(JObject args)
        {
            var cityId = Args.Long(args, "city_id", 1, long.MaxValue);
            var world = DiplomacyWorld.Require();
            var city = DiplomacyWorld.City(world, cityId);
            var leader = city.hasLeader() ? city.leader : null;
            var kingdom = city.kingdom;
            var problem = DiplomacyRules.CityRebel(
                city.id,
                city.isAlive(),
                leader != null,
                kingdom != null,
                kingdom == null ? null : DiplomacyWorld.Check(world, kingdom));
            if (problem != null)
                throw new WorldRejection("GAME_REJECTED", problem);
            if (leader == null || kingdom == null)
                throw new WorldRejection("GAME_REJECTED", $"city {city.id} has no leader");

            var before = kingdom.id;
            RebellionStarter.Start(world, city, leader);
            var afterCity = city.kingdom?.id;
            var afterLeader = leader.kingdom?.id;
            return new JObject
            {
                ["new_kingdom_id"] = DiplomacyJson.Id(
                    DiplomacyRules.NewKingdomId(before, afterCity, afterLeader)),
            };
        }
    }
}
