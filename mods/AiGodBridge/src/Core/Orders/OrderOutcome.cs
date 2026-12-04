using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Orders;

/// <summary>
/// The `aigod_actor_order` result of CONTRACTS.md section 2.3: <c>accepted</c>, and the
/// <c>reason</c> the game refused the order. <see cref="ToJson"/> always emits both keys,
/// with an explicit null for the reason of an accepted order.
/// </summary>
public sealed class OrderOutcome
{
    /// <summary>Reason for <c>ai.ExecuteEvent.False</c>: the game found no path to the tile.</summary>
    public const string NoPath = "no path to the tile";

    /// <summary>Reason for <c>ai.ExecuteEvent.Continue</c>: the call started no path.</summary>
    public const string NoPathStarted = "the game started no path";

    private OrderOutcome(bool accepted, string? reason)
    {
        Accepted = accepted;
        Reason = reason;
    }

    /// <summary>True when the game took the order.</summary>
    public bool Accepted { get; }

    /// <summary>Why the game refused it; null when it accepted.</summary>
    public string? Reason { get; }

    /// <summary>The game took the order.</summary>
    public static OrderOutcome Accept() => new(true, null);

    /// <summary>The game refused the order, and <paramref name="reason"/> says why.</summary>
    public static OrderOutcome Refuse(string reason) => new(false, reason);

    /// <summary>The outcome of a <c>go_to</c> order, from the game's answer.</summary>
    public static OrderOutcome ForMove(MoveAnswer answer)
    {
        switch (answer)
        {
            case MoveAnswer.Accepted:
                return Accept();
            case MoveAnswer.Refused:
                return Refuse(NoPath);
            default:
                return Refuse(NoPathStarted);
        }
    }

    public JObject ToJson() => new()
    {
        ["accepted"] = Accepted,
        ["reason"] = Reason == null ? JValue.CreateNull() : new JValue(Reason),
    };
}
