using AiGodBridge.Core;

namespace AiGodBridge.Game.Actors;

/// <summary>
/// Finds one actor by id and changes the two fields <c>aigod_actor_set</c> owns, so the
/// command class stays thin and the game calls live in one place.
/// </summary>
internal static class ActorLookup
{
    /// <summary>
    /// The living actor with this id. A missing actor, or a dead one the game has not
    /// disposed yet (<c>SystemManager.get</c> still returns it), is <c>BAD_ARGS</c> with the
    /// contract message <c>"actor &lt;id&gt; not found"</c>, as CONTRACTS.md sections 1 and 2.3 ask.
    /// </summary>
    public static global::Actor Require(global::MapBox world, long actorId)
    {
        var actor = world.units.get(actorId);
        if (actor == null || !actor.isAlive())
            throw ArgError.NotFound("actor", actorId);
        return actor;
    }

    /// <summary>
    /// Rename the actor the way the unit window's name field does: mark the name as custom,
    /// then set it through <c>Actor.setName</c> so the name history is tracked.
    /// </summary>
    public static void Rename(global::MapBox world, global::Actor actor, string name)
    {
        if (actor.isRekt())
            return;
        actor.data.custom_name = true;
        actor.setName(name);
        var actorId = actor.getID();

        foreach (var city in world.cities)
        {
            if (city.isRekt())
                continue;
            city.updateRulers();
            if (city.data.founder_id == actorId)
                city.data.founder_name = name;
        }

        foreach (var army in world.armies)
        {
            if (army.isRekt())
                continue;
            army.updateCaptains();
        }

        foreach (var kingdom in world.kingdoms)
        {
            if (kingdom.isRekt())
                continue;
            kingdom.updateRulers();
        }

        foreach (var war in world.wars)
        {
            if (war.isRekt())
                continue;
            if (war.data.started_by_actor_id == actorId)
                war.data.started_by_actor_name = name;
        }

        foreach (var alliance in world.alliances)
        {
            if (alliance.isRekt())
                continue;
            if (alliance.data.founder_actor_id == actorId)
                alliance.data.founder_actor_name = name;
        }

        foreach (var religion in world.religions)
        {
            if (religion.isRekt())
                continue;
            if (religion.data.creator_id == actorId)
                religion.data.creator_name = name;
        }

        foreach (var culture in world.cultures)
        {
            if (culture.isRekt())
                continue;
            if (culture.data.creator_id == actorId)
                culture.data.creator_name = name;
        }

        foreach (var language in world.languages)
        {
            if (language.isRekt())
                continue;
            if (language.data.creator_id == actorId)
                language.data.creator_name = name;
        }

        foreach (var clan in world.clans)
        {
            if (clan.isRekt())
                continue;
            if (clan.data.founder_actor_id == actorId)
                clan.data.founder_actor_name = name;
            clan.updateChiefs();
        }

        foreach (var family in world.families)
        {
            if (family.isRekt())
                continue;
            if (family.data.main_founder_id_1 == actorId)
                family.data.founder_actor_name_1 = name;
            if (family.data.main_founder_id_2 == actorId)
                family.data.founder_actor_name_2 = name;
        }

        foreach (var book in world.books)
        {
            if (book.isRekt())
                continue;
            if (book.data.author_id == actorId)
                book.data.author_name = name;
        }

        foreach (var plot in world.plots)
        {
            if (plot.isRekt())
                continue;
            if (plot.data.founder_id == actorId)
                plot.data.founder_name = name;
        }

        foreach (var item in world.items)
        {
            if (item.isRekt())
                continue;
            if (item.data.creator_id == actorId)
                item.data.by = name;
        }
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
