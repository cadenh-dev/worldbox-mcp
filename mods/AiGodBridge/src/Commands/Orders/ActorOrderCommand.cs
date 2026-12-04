using AiGodBridge.Core;
using AiGodBridge.Core.Orders;
using AiGodBridge.Game;
using AiGodBridge.Game.Orders;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Orders;

/// <summary>
/// <c>aigod_actor_order</c>: send one actor to a tile, at another actor, or stop it. The
/// order is sent once; the game's AI may replace it a few seconds later, so the caller
/// re-issues an order that must stand (CONTRACTS.md section 2.3).
/// </summary>
[AiGodCommand]
internal sealed class ActorOrderCommand : AiGodCommandBase
{
    public override string Name => "aigod_actor_order";

    public override string Description =>
        "Sends one actor to a tile (go_to), at another actor (attack), or tells it to stop. "
        + "go_to needs x and y, attack needs target_actor_id, and stop takes neither, so an "
        + "argument the action does not use is refused. accepted is false when the game "
        + "refused the order and reason then says why. The game's own AI may override an "
        + "order a few seconds later: the order is sent once, nothing is repeated or "
        + "scheduled here, and the caller re-issues an order that must stand. "
        + "The unit only walks where the game can path it: another island, blocked ground "
        + "or deep water can be refused even though the tile is on the map.";

    // Changes the world, so it is an action, not a read.
    public override CommandCategory Category => CommandCategory.Action;

    // x and y cover the whole integer range on purpose: the map size is not known while the
    // schema is built, and an off-map tile is OUT_OF_BOUNDS, a check only the game can make.
    public override JObject Schema => new SchemaBuilder()
        .Long("actor_id", 0, long.MaxValue)
        .Enum("action", OrderAction.All)
        .Int("x", int.MinValue, int.MaxValue, required: false)
        .Int("y", int.MinValue, int.MaxValue, required: false)
        .Long("target_actor_id", 0, long.MaxValue, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        // Which argument belongs to which action is decided in Core/Orders, with tests.
        var request = OrderRequest.From(args);
        return ActorOrderRunner.Apply(world, request);
    }
}
