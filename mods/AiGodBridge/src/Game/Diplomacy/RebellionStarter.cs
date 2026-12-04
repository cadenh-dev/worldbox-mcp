namespace AiGodBridge.Game.Diplomacy
{
    internal static class RebellionStarter
    {
        public const string PlotAssetId = "rebellion";

        // On WorldBox 0.51.2, PlotManager.tryStartPlot for the rebellion asset creates the
        // plot and returns true. DiplomacyHelpersRebellion.startRebellion, which makes the
        // new kingdom, runs later as the plot action. This method uses that fallback only
        // when the asset is missing or tryStartPlot returns false. The caller then looks
        // for a kingdom id that changed in this same call.
        public static void Start(global::MapBox world, global::City city, global::Actor leader)
        {
            var library = global::AssetManager.plots_library;
            var asset = library?.get(PlotAssetId);
            global::Plot? plot = null;
            var started = false;
            if (asset != null)
            {
                started = world.plots.tryStartPlot(leader, asset, true);
                plot = leader.plot;
            }

            if (asset != null && started)
                return;

            if (plot == null)
            {
                if (asset == null)
                    throw new WorldRejection("GAME_REJECTED", "rebellion plot could not start");
                plot = world.plots.newPlot(leader, asset, true);
            }

            global::DiplomacyHelpersRebellion.startRebellion(leader, plot, false);
        }
    }
}
