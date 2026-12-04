namespace AiGodBridge.Game;

public static class WorldGuard
{
    public static MapBox? LoadedWorld()
    {
        var world = World.world;
        return world != null && !Config.worldLoading ? world : null;
    }

    public static MapBox RequireWorld() =>
        LoadedWorld() ?? throw new WorldRejection("GAME_REJECTED", "no world loaded");
}
