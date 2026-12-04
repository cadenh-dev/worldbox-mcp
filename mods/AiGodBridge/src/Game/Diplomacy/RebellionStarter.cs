namespace AiGodBridge.Game.Diplomacy
{
    internal static class RebellionStarter
    {
        public static long Start(global::MapBox world, global::City city, global::Actor leader)
        {
            var asset = global::AssetManager.plots_library?.get("rebellion");
            if (asset == null)
                throw new WorldRejection("GAME_REJECTED", "rebellion plot type is unavailable");
            if (!asset.isAllowedByWorldLaws())
                throw new WorldRejection("GAME_REJECTED", "rebellions are switched off by a world law");
            if (!leader.hasClan())
                throw new WorldRejection("GAME_REJECTED", $"city {city.id}'s leader has no clan");
            if (leader.kingdom != city.kingdom || !leader.isKingdomCiv())
                throw new WorldRejection("GAME_REJECTED",
                    $"city {city.id}'s leader is not a unit of its civilized kingdom");
            if (leader.city != city || !leader.isCityLeader())
                throw new WorldRejection("GAME_REJECTED", $"city {city.id}'s leader is not assigned to the city");
            if (asset.check_can_be_forced?.Invoke(leader) == false)
                throw new WorldRejection("GAME_REJECTED", $"city {city.id}'s rebellion plot cannot be forced");

            if (!world.plots.tryStartPlot(leader, asset, pForced: true) || leader.plot == null)
                throw new WorldRejection("GAME_REJECTED", "rebellion plot could not start");
            return leader.plot.id;
        }
    }
}
