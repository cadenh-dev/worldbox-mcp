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
            "Starts a rebellion plot for a city's leader and returns its plot_id. " +
            "The new kingdom appears later, so new_kingdom_id is normally null.";
        public override CommandCategory Category => CommandCategory.Action;
        public override JObject Schema => new SchemaBuilder()
            .Long("city_id", 1, long.MaxValue)
            .Build();

        public override object Execute(JObject args)
        {
            var cityId = Args.Long(args, "city_id", 1, long.MaxValue);
            var world = DiplomacyWorld.Require();
            var city = DiplomacyWorld.City(world, cityId);
            var leader = city.leader;
            var kingdom = city.kingdom;
            var asset = global::AssetManager.plots_library?.get("rebellion");
            var civilizedUnit = kingdom != null && leader?.kingdom == kingdom && leader.isKingdomCiv();
            var assignedToCity = leader?.city == city && leader.isCityLeader();
            DiplomacyWorld.Reject(DiplomacyRules.CityRebel(
                city.id,
                city.isAlive(),
                leader != null && leader.isAlive(),
                kingdom == null ? null : DiplomacyWorld.Check(world, kingdom),
                leaderIsKing: leader?.isKing() == true,
                capital: kingdom != null && city.isCapitalCity(),
                oneCity: kingdom?.countCities() == 1,
                leaderHasPlot: leader?.hasPlot() == true,
                plotAvailable: asset != null,
                worldLawsAllow: asset?.isAllowedByWorldLaws() == true,
                hasClan: leader?.hasClan() == true,
                civilizedUnit: civilizedUnit,
                assignedToCity: assignedToCity,
                canBeForced: civilizedUnit && assignedToCity && asset?.check_can_be_forced?.Invoke(leader) != false));

            var before = kingdom!.id;
            var plotId = RebellionStarter.Start(world, asset!, leader!);
            var afterCity = city.kingdom?.id;
            var afterLeader = leader!.kingdom?.id;
            return new JObject
            {
                ["plot_id"] = plotId,
                ["new_kingdom_id"] = DiplomacyJson.Id(
                    DiplomacyRules.NewKingdomId(before, afterCity, afterLeader)),
            };
        }
    }
}
