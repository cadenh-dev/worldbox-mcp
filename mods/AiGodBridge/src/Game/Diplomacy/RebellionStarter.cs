namespace AiGodBridge.Game.Diplomacy
{
    internal static class RebellionStarter
    {
        public static long Start(global::MapBox world, global::PlotAsset asset, global::Actor leader)
        {
            if (!world.plots.tryStartPlot(leader, asset, pForced: true) || leader.plot == null)
                throw new WorldRejection("GAME_REJECTED", "rebellion plot could not start");
            return leader.plot.id;
        }
    }
}
