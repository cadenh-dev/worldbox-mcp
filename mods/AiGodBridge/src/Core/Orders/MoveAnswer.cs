namespace AiGodBridge.Core.Orders;

/// <summary>
/// How the game answered a <c>go_to</c> order, named without the game's own
/// <c>ai.ExecuteEvent</c> so this folder stays free of game types.
/// </summary>
public enum MoveAnswer
{
    /// <summary>
    /// <c>ai.ExecuteEvent.True</c>: the game started a path. This is the only success value
    /// `Actor.goTo` returns.
    /// </summary>
    Accepted,

    /// <summary>
    /// <c>ai.ExecuteEvent.False</c>: the game found no path (wrong island, water, blocked).
    /// </summary>
    Refused,

    /// <summary>
    /// <c>ai.ExecuteEvent.Continue</c>: the call started nothing, so it is not a success.
    /// </summary>
    NotStarted,
}
