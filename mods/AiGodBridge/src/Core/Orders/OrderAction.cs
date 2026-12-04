namespace AiGodBridge.Core.Orders;

/// <summary>
/// The three actions of `aigod_actor_order` (CONTRACTS.md section 2.3). The ids are the
/// contract's lowercase strings and are also the schema's enum.
/// </summary>
public static class OrderAction
{
    /// <summary>Send the actor to a tile: `x` and `y` are required.</summary>
    public const string GoTo = "go_to";

    /// <summary>Send the actor at another actor: `target_actor_id` is required.</summary>
    public const string Attack = "attack";

    /// <summary>Cancel the actor's current task and movement: no other argument is allowed.</summary>
    public const string Stop = "stop";

    /// <summary>Every action, in the order the schema lists them.</summary>
    public static readonly string[] All = { GoTo, Attack, Stop };
}
