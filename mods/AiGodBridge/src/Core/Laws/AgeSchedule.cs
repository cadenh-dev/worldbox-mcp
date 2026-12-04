namespace AiGodBridge.Core.Laws;

/// <summary>When a new world age starts.</summary>
public enum AgeWhen
{
    /// <summary>Put the age in the next wheel slot; the current age keeps running.</summary>
    Next,

    /// <summary>Put the age in the next slot and start it now.</summary>
    Now,
}

/// <summary>One age change: the wheel slot to write and whether to advance.</summary>
public readonly struct AgePlan
{
    public AgePlan(int slotIndex, bool startNextAge)
    {
        SlotIndex = slotIndex;
        StartNextAge = startNextAge;
    }

    /// <summary>Wheel slot that receives the new age.</summary>
    public int SlotIndex { get; }

    /// <summary>True when the game must advance to that slot straight away.</summary>
    public bool StartNextAge { get; }
}

public static class AgeSchedule
{
    public const string WhenNext = "next";
    public const string WhenNow = "now";

    /// <summary>Accepted `when` values, in the order the schema lists them.</summary>
    public static readonly string[] WhenNames = { WhenNext, WhenNow };

    /// <summary>
    /// Slot after <paramref name="currentSlot"/>, wrapping around the wheel.
    /// Matches `Toolbox.loopIndex(index + 1, length)` in the game.
    /// </summary>
    public static int NextSlotIndex(int currentSlot, int slotCount)
    {
        if (slotCount < 1)
            return 0;

        return ((currentSlot + 1) % slotCount + slotCount) % slotCount;
    }

    /// <summary>Plans one age change for a wheel of <paramref name="slotCount"/> slots.</summary>
    public static AgePlan Plan(AgeWhen when, int currentSlot, int slotCount) =>
        new(NextSlotIndex(currentSlot, slotCount), when == AgeWhen.Now);

    public static AgeWhen ParseWhen(string when) => when == WhenNow ? AgeWhen.Now : AgeWhen.Next;
}
