namespace AiGodBridge.Core.Chronicle;

internal static class AgeChangedEvent
{
    public static RawEventData? Create(string? currentId, string? previousId, double gameTime, int year)
    {
        if (string.IsNullOrEmpty(currentId) || currentId == previousId)
            return null;

        return new RawEventData("aigod_age_changed", gameTime, year,
            special1: currentId, special2: previousId);
    }
}
