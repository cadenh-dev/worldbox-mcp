using AiGodBridge.Core.Orders;

namespace AiGodBridge.Game.Orders;

/// <summary>
/// The three game calls behind <c>aigod_actor_order</c>, one method each, so the game side
/// has one file to read and the command classes stay thin.
/// </summary>
internal static class ActorOrders
{
    /// <summary>
    /// <c>Actor.goTo(WorldTile, ...)</c> (GAME_API.md section 5): it clears the old path,
    /// records the tile target and asks the pathfinder. <c>ai.ExecuteEvent.True</c> is the
    /// only success value; <c>False</c> means the game refused the path (wrong island, water,
    /// blocked) and <c>Continue</c> starts nothing.
    /// </summary>
    public static MoveAnswer GoTo(global::Actor actor, global::WorldTile tile)
    {
        actor.stopSleeping();
        Stop(actor);
        switch (actor.goTo(tile))
        {
            case global::ai.ExecuteEvent.True:
                return MoveAnswer.Accepted;
            case global::ai.ExecuteEvent.False:
                return MoveAnswer.Refused;
            default:
                return MoveAnswer.NotStarted;
        }
    }

    public static void Attack(global::Actor actor, global::Actor target)
    {
        actor.cancelAllBeh();
        actor.addAggro(target);
        actor.startFightingWith(target);
    }

    /// <summary>
    /// Cancel the current task and the movement. <c>Actor.cancelAllBeh()</c> is the game's own
    /// "drop everything": it clears the behaviours and the task, and through <c>clearTasks()</c>
    /// it exits a building, drops the attack target, drops the tile target and calls
    /// <c>stopMovement()</c>. The explicit <c>stopMovement()</c> after it repeats the step the
    /// game's own player order repeats (<c>PlayerControl.tryToMoveSelectedUnit</c>).
    /// </summary>
    public static void Stop(global::Actor actor)
    {
        actor.cancelAllBeh();
        actor.stopMovement();
    }
}
