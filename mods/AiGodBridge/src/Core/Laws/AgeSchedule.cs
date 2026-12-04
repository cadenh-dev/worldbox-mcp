namespace AiGodBridge.Core.Laws;

/// <summary>When a new world age starts.</summary>
public enum AgeWhen
{
    /// <summary>Put the age in the next wheel slot; the current age keeps running.</summary>
    Next,

    /// <summary>Put the age in the next slot and start it now.</summary>
    Now,
}

/// <summary>
/// The `when` argument of `aigod_age_set`. The wheel slot itself comes from the game
/// (`WorldAgeManager.getNextSlotIndex`), so nothing here duplicates the game's indexing.
/// </summary>
public static class AgeSchedule
{
    public const string WhenNext = "next";
    public const string WhenNow = "now";

    /// <summary>Accepted `when` values, in the order the schema lists them.</summary>
    public static readonly string[] WhenNames = { WhenNext, WhenNow };

    public static AgeWhen ParseWhen(string when) => when == WhenNow ? AgeWhen.Now : AgeWhen.Next;
}
