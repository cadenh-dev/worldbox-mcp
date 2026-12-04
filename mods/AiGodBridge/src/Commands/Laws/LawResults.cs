using AiGodBridge.Game.Laws;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Commands.Laws;

/// <summary>Result objects of the law and age commands, with every contract key present.</summary>
internal static class LawResults
{
    /// <summary>`aigod_law_set` result.</summary>
    public static JObject Law(string id, bool enabled) => new()
    {
        ["id"] = id,
        ["enabled"] = enabled,
    };

    /// <summary>`aigod_age_get` result.</summary>
    public static JObject AgeStatus(WorldAgeManager manager) => new()
    {
        ["current_id"] = AgeClock.CurrentId(manager),
        ["next_id"] = AgeClock.NextId(manager),
        ["seconds_to_next"] = AgeClock.SecondsToNext(manager),
        ["paused"] = AgeClock.Paused(manager),
    };

    /// <summary>`aigod_age_set` result.</summary>
    public static JObject AgeChange(WorldAgeManager manager) => new()
    {
        ["current_id"] = AgeClock.CurrentId(manager),
        ["next_id"] = AgeClock.NextId(manager),
    };
}
