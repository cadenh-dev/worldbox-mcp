using System;
using AiGodBridge.Core.Orders;
using AiGodBridge.Game.Actors;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.Orders;

/// <summary>
/// Runs one validated <c>aigod_actor_order</c> call: the actor lookup, the tile lookup with
/// its <c>OUT_OF_BOUNDS</c> rejection, and the result of the game call.
/// </summary>
internal static class ActorOrderRunner
{
    public static JObject Apply(global::MapBox world, OrderRequest request)
    {
        // A dead actor is "actor <id> not found" for every section 2.3 command.
        var actor = ActorLookup.Require(world, request.ActorId);
        switch (request.Action)
        {
            case OrderAction.GoTo:
                return GoTo(world, actor, request);
            case OrderAction.Attack:
                return Attack(world, actor, request);
            case OrderAction.Stop:
                ActorOrders.Stop(actor);
                return OrderOutcome.Accept().ToJson();
            default:
                // OrderRequest.From accepts only the three actions.
                throw new InvalidOperationException(
                    FormattableString.Invariant($"unknown action '{request.Action}'"));
        }
    }

    private static JObject GoTo(global::MapBox world, global::Actor actor, OrderRequest request)
    {
        // From() refuses a go_to order without both coordinates, so they are set here.
        var x = request.X!.Value;
        var y = request.Y!.Value;
        var tile = world.GetTile(x, y);
        if (tile == null)
        {
            var width = global::MapBox.width;
            var height = global::MapBox.height;
            throw new WorldRejection("OUT_OF_BOUNDS",
                FormattableString.Invariant($"({x}, {y}) is outside the {width}x{height} map"));
        }

        return OrderOutcome.ForMove(ActorOrders.GoTo(actor, tile)).ToJson();
    }

    private static JObject Attack(global::MapBox world, global::Actor actor, OrderRequest request)
    {
        // From() refuses a missing target and a self-attack; Require() refuses a dead one.
        var target = ActorLookup.Require(world, request.TargetActorId!.Value);
        ActorOrders.Attack(actor, target);
        return OrderOutcome.Accept().ToJson();
    }
}
