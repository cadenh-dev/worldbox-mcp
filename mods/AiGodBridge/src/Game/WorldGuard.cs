namespace AiGodBridge.Game;

public static class WorldGuard
{
    public static MapBox? LoadedWorld()
    {
        var world = World.world;
        if (world == null || Config.worldLoading || world.map_stats == null ||
            world.era_manager?.getCurrentAge()?.id is null)
            return null;

        return world;
    }

    public static MapBox RequireWorld() =>
        LoadedWorld() ?? throw new WorldRejection("GAME_REJECTED", "no world loaded");
}
