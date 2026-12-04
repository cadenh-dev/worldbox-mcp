namespace AiGodBridge.Game.Kingdoms;

/// <summary>
/// Renames a city the way <c>CityWindow.onNameChange</c> does: mark the name as
/// custom, set it through <c>NanoObject.setName</c> so the past names are
/// tracked, then rewrite every cached copy of the old name.
/// </summary>
internal static class CityRenamer
{
    public static void Rename(global::MapBox world, global::City city, string name)
    {
        // WindowMetaGeneric.onNameChange: the same two steps, then the caches.
        city.data.custom_name = true;
        city.setName(name);
        var cityId = city.getID();

        foreach (var religion in world.religions)
        {
            if (!religion.isRekt() && religion.data.creator_city_id == cityId)
                religion.data.creator_city_name = name;
        }

        foreach (var culture in world.cultures)
        {
            if (!culture.isRekt() && culture.data.creator_city_id == cityId)
                culture.data.creator_city_name = name;
        }

        foreach (var clan in world.clans)
        {
            if (!clan.isRekt() && clan.data.founder_city_id == cityId)
                clan.data.founder_city_name = name;
        }

        foreach (var language in world.languages)
        {
            if (!language.isRekt() && language.data.creator_city_id == cityId)
                language.data.creator_city_name = name;
        }

        foreach (var family in world.families)
        {
            if (!family.isRekt() && family.data.founder_city_id == cityId)
                family.data.founder_city_name = name;
        }

        foreach (var book in world.books)
        {
            if (!book.isRekt() && book.data.author_city_id == cityId)
                book.data.author_city_name = name;
        }
    }
}
