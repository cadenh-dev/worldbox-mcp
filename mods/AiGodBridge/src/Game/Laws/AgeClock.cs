using System;
using System.Collections.Generic;
using AiGodBridge.Core.Laws;

namespace AiGodBridge.Game.Laws;

/// <summary>
/// Reads and changes the world age through the age window's own manager calls.
/// </summary>
/// <remarks>
/// `aigod_age_set when=next` mirrors a drag onto a wheel piece
/// (`WorldAgesWindow.setAgeAndSelectPieceInstance` without the slot switch):
/// `era_manager.setAgeToSlot(asset, getNextSlotIndex())`.
/// `when=now` then calls `era_manager.startNextAge(0.5f)`, which is exactly the window's
/// "next age" button (`nextAgeAction`). The age wheel and the wheel arrows read
/// `era_manager.getCurrentSlotIndex()` and `getAgeFromSlot(i)`, so both update.
/// </remarks>
internal static class AgeClock
{
    public const string UnknownAge = "age_unknown";

    public static WorldAgeManager Require()
    {
        var world = WorldGuard.RequireWorld();
        var manager = world.era_manager;
        if (manager?.getCurrentAge() == null || world.map_stats?.world_ages_slots == null)
            throw new WorldRejection("GAME_REJECTED", "no world loaded");

        return manager;
    }

    public static IReadOnlyList<WorldAgeAsset> Catalog() => global::AssetManager.era_library.list;

    public static IEnumerable<string> KnownIds()
    {
        foreach (var asset in Catalog())
            yield return asset.id;
    }

    /// <summary>
    /// The age asset for an id. `age_unknown` is refused: the game replaces it with a random
    /// normal age whenever it sets an age (`WorldAgeManager.checkAge`), so scheduling it
    /// would change the age to something the caller did not ask for.
    /// </summary>
    public static WorldAgeAsset Asset(string ageId)
    {
        if (!global::AssetManager.era_library.has(ageId))
            throw LawErrors.UnknownAsset("age", ageId, KnownIds());
        if (ageId == UnknownAge)
            throw LawErrors.BadArgs(
                $"age: '{UnknownAge}' is the game's placeholder for an empty age slot; "
                + "choose a real age id from aigod_age_get or the age wheel");

        return global::AssetManager.era_library.get(ageId);
    }

    /// <summary>Number of slots on the age wheel. The game uses eight.</summary>
    public static int SlotCount() => global::World.world.map_stats.world_ages_slots.Length;

    public static int CurrentSlot(WorldAgeManager manager) => manager.getCurrentSlotIndex();

    public static string CurrentId(WorldAgeManager manager) => manager.getCurrentAge()?.id ?? UnknownAge;

    public static string NextId(WorldAgeManager manager) => manager.getNextAge()?.id ?? UnknownAge;

    public static double SecondsToNext(WorldAgeManager manager)
    {
        var stats = global::World.world.map_stats;
        return AgeTiming.SecondsToNext(stats.current_world_ages_duration, stats.current_age_progress);
    }

    public static bool Paused(WorldAgeManager manager) => manager.isPaused();

    /// <summary>
    /// Puts <paramref name="asset"/> in the planned wheel slot, then starts it when
    /// <paramref name="plan"/> says so. `startNextAge` advances onto exactly the slot that
    /// was just written (`getNextSlotIndex`), so the requested age becomes the current one.
    /// </summary>
    public static void Apply(WorldAgeManager manager, WorldAgeAsset asset, AgePlan plan)
    {
        manager.setAgeToSlot(asset, plan.SlotIndex);
        if (plan.StartNextAge)
            manager.startNextAge(0.5f);
    }
}
