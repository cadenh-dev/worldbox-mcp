namespace AiGodBridge.Game;

public static class WorldGuard
{
    public static global::MapBox? LoadedWorld() => LoadedWorld(out _);

    public static global::MapBox RequireWorld() => RequireWorld(out _);

    public static global::MapBox RequireWorld(out string ageId)
    {
        var world = LoadedWorld(out var currentAgeId)
            ?? throw new WorldRejection("GAME_REJECTED", "no world loaded");
        ageId = currentAgeId!;
        return world;
    }

    private static global::MapBox? LoadedWorld(out string? ageId)
    {
        ageId = null;
        var world = global::World.world;
        if (world == null || global::Config.worldLoading || world.map_stats == null)
            return null;

        ageId = world.era_manager?.getCurrentAge()?.id;
        return ageId is null ? null : world;
    }
}
