using AiGodBridge.Core;

namespace AiGodBridge.Game.Actors;

/// <summary>
/// Finds one actor by id and changes the two fields <c>aigod_actor_set</c> owns, so the
/// command class stays thin and the game calls live in one place.
/// </summary>
internal static class ActorLookup
{
    /// <summary>
    /// The actor with this id. A missing actor is <c>BAD_ARGS</c> with the contract message
    /// <c>"actor &lt;id&gt; not found"</c>, as CONTRACTS.md section 1 asks.
    /// </summary>
    public static global::Actor Require(global::MapBox world, long actorId) =>
        world.units.get(actorId) ?? throw ArgError.NotFound("actor", actorId);

    /// <summary>
    /// Rename the actor the way the unit window's name field does: mark the name as custom,
    /// then set it through <c>Actor.setName</c> so the name history is tracked.
    /// </summary>
    public static void Rename(global::Actor actor, string name)
    {
        actor.data.custom_name = true;
        actor.setName(name);
    }

    /// <summary>
    /// Set the favorite flag. The game only offers a toggle, so this calls it only when the
    /// requested state differs from the current one.
    /// </summary>
    public static void SetFavorite(global::Actor actor, bool favorite)
    {
        if (actor.isFavorite() != favorite)
            actor.switchFavorite();
    }
}
