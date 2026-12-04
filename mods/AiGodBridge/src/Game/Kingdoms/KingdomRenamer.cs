namespace AiGodBridge.Game.Kingdoms;

/// <summary>
/// Renames a kingdom the way <c>KingdomWindow.onNameChange</c> does: mark the
/// name as custom, set it through <c>NanoObject.setName</c> so the past names
/// are tracked, then rewrite every cached copy of the old name.
/// </summary>
internal static class KingdomRenamer
{
    public static void Rename(global::MapBox world, global::Kingdom kingdom, string name)
    {
        // WindowMetaGeneric.onNameChange: the same two steps, then the caches.
        kingdom.data.custom_name = true;
        kingdom.setName(name);
        var kingdomId = kingdom.getID();

        foreach (var war in world.wars)
        {
            if (!war.isRekt() && war.data.started_by_kingdom_id == kingdomId)
                war.data.started_by_kingdom_name = name;
        }

        foreach (var alliance in world.alliances)
        {
            if (!alliance.isRekt() && alliance.data.founder_kingdom_id == kingdomId)
                alliance.data.founder_kingdom_name = name;
        }

        foreach (var religion in world.religions)
        {
            if (!religion.isRekt() && religion.data.creator_kingdom_id == kingdomId)
                religion.data.creator_kingdom_name = name;
        }

        foreach (var culture in world.cultures)
        {
            if (!culture.isRekt() && culture.data.creator_kingdom_id == kingdomId)
                culture.data.creator_kingdom_name = name;
        }

        foreach (var clan in world.clans)
        {
            if (!clan.isRekt() && clan.data.founder_kingdom_id == kingdomId)
                clan.data.founder_kingdom_name = name;
        }

        foreach (var language in world.languages)
        {
            if (!language.isRekt() && language.data.creator_kingdom_id == kingdomId)
                language.data.creator_kingdom_name = name;
        }

        foreach (var family in world.families)
        {
            if (!family.isRekt() && family.data.founder_kingdom_id == kingdomId)
                family.data.founder_kingdom_name = name;
        }

        foreach (var book in world.books)
        {
            if (!book.isRekt() && book.data.author_kingdom_id == kingdomId)
                book.data.author_kingdom_name = name;
        }

        foreach (var item in world.items)
        {
            if (!item.isRekt() && item.data.creator_kingdom_id == kingdomId)
                item.data.from = name;
        }

        foreach (var army in world.armies)
        {
            // Army.getKingdom() throws without a captain and a city, so compare
            // the resolved kingdom through the same null-safe copy g08 uses.
            if (!army.isRekt() && ArmyKingdom(army) == kingdom)
                army.onKingdomNameChange();
        }
    }

    /// <summary>Null-safe copy of <c>Army.getKingdom()</c>, which throws with no captain and no city.</summary>
    private static global::Kingdom? ArmyKingdom(global::Army army)
    {
        var captain = army.getCaptain();
        if (captain != null && captain.isAlive() && captain.kingdom != null)
            return captain.kingdom;
        var city = army.getCity();
        if (city != null && city.isAlive() && city.kingdom != null)
            return city.kingdom;
        return null;
    }
}
