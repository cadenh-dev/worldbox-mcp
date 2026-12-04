namespace AiGodBridge.Core.Kingdoms;

/// <summary>
/// Which objects the kingdom and city edits accept. The game keeps wild
/// kingdoms (animals, bandits) in a separate manager with non-positive ids and
/// a dead kingdom or city can still be found for a frame; both are
/// <c>"&lt;kind&gt; &lt;id&gt; not found"</c> for CONTRACTS.md section 2.13.
/// </summary>
public static class EditTarget
{
    /// <summary>Living, civilized, with a positive id: the kingdoms the game lets a player rename.</summary>
    public static bool KingdomEditable(long id, bool alive, bool civilized) =>
        id > 0 && alive && civilized;

    /// <summary>Living, with a positive id.</summary>
    public static bool CityEditable(long id, bool alive) => id > 0 && alive;
}
