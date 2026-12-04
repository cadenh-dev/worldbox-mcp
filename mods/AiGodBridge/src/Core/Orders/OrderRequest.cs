using System;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Orders;

/// <summary>
/// One validated <c>aigod_actor_order</c> call: the actor, the action, and only the
/// arguments that action uses.
///
/// Which arguments an action requires is a property of the action, not of the JSON schema
/// (the contract declares <c>x</c>, <c>y</c> and <c>target_actor_id</c> optional for every
/// action), so the rules live here where they have tests. An argument that belongs to
/// another action is <c>BAD_ARGS</c>, never silently ignored.
/// </summary>
public sealed class OrderRequest
{
    private static readonly string[] Declared =
        { "actor_id", "action", "x", "y", "target_actor_id" };

    private OrderRequest(long actorId, string action, int? x, int? y, long? targetActorId)
    {
        ActorId = actorId;
        Action = action;
        X = x;
        Y = y;
        TargetActorId = targetActorId;
    }

    /// <summary>The actor that receives the order.</summary>
    public long ActorId { get; }

    /// <summary>One of <see cref="OrderAction"/>.</summary>
    public string Action { get; }

    /// <summary>The tile x of a <c>go_to</c> order; null for the other actions.</summary>
    public int? X { get; }

    /// <summary>The tile y of a <c>go_to</c> order; null for the other actions.</summary>
    public int? Y { get; }

    /// <summary>The target of an <c>attack</c> order; null for the other actions.</summary>
    public long? TargetActorId { get; }

    /// <summary>
    /// Read and validate the arguments, or throw <see cref="ArgError"/> (mapped to
    /// <c>BAD_ARGS</c>) with the message the caller can act on.
    ///
    /// A tile is only checked against the map later, on the game side, because the map size
    /// is not an argument: an off-map tile is <c>OUT_OF_BOUNDS</c>, not <c>BAD_ARGS</c>.
    /// Negative and very large coordinates therefore pass this method.
    /// </summary>
    public static OrderRequest From(JObject args)
    {
        RejectUnknown(args);
        var actorId = Args.Long(args, "actor_id", 0, long.MaxValue);
        var action = Args.Enum(args, "action", OrderAction.All);
        switch (action)
        {
            case OrderAction.GoTo:
                // Args.Int throws "x: is required" for a missing or null coordinate.
                RejectOther(args, action, "target_actor_id");
                return new OrderRequest(actorId, action,
                    Args.Int(args, "x", int.MinValue, int.MaxValue),
                    Args.Int(args, "y", int.MinValue, int.MaxValue),
                    null);
            case OrderAction.Attack:
                RejectOther(args, action, "x", "y");
                var targetActorId = Args.Long(args, "target_actor_id", 0, long.MaxValue);
                if (targetActorId == actorId)
                    throw new ArgError("target_actor_id", "an actor cannot attack itself");
                return new OrderRequest(actorId, action, null, null, targetActorId);
            case OrderAction.Stop:
                RejectOther(args, action, "x", "y", "target_actor_id");
                return new OrderRequest(actorId, action, null, null, null);
            default:
                // Args.Enum already refused every other action.
                throw new ArgError("action",
                    FormattableString.Invariant($"must be one of: {string.Join(", ", OrderAction.All)}"));
        }
    }

    private static void RejectUnknown(JObject args)
    {
        foreach (var property in args.Properties())
        {
            if (Array.IndexOf(Declared, property.Name) < 0)
                throw new ArgError(property.Name, "unknown argument");
        }
    }

    private static void RejectOther(JObject args, string action, params string[] names)
    {
        foreach (var name in names)
        {
            var token = args[name];
            if (token == null || token.Type == JTokenType.Null)
                continue;
            throw new ArgError(name, FormattableString.Invariant($"does not apply to {action}"));
        }
    }
}
