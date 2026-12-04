using AiGodBridge.Core.Actors;

namespace AiGodBridge.Core.Kingdoms;

/// <summary>
/// The name rule of CONTRACTS.md section 2.3 for <c>aigod_kingdom_set</c> and
/// <c>aigod_city_set</c>: 1 to 40 characters after trimming, no control
/// characters. The contract has one name rule for every rename, so this area
/// uses the rule owned by the actor editor instead of copying it.
/// </summary>
public static class MetaName
{
    public const int MinLength = ActorName.MinLength;
    public const int MaxLength = ActorName.MaxLength;

    /// <summary>
    /// The trimmed name, or null when the value is not a usable name; the
    /// caller turns that into <c>BAD_ARGS</c>.
    /// </summary>
    public static string? Normalize(string? value) => ActorName.Normalize(value);

    /// <summary>
    /// True when the requested name is a real change. The game's windows skip a
    /// rename whose trimmed text equals the current name, cached names included.
    /// </summary>
    public static bool Changes(string? current, string requested) =>
        !string.Equals((current ?? "").Trim(), requested, System.StringComparison.Ordinal);
}
