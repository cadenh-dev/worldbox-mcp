using System.Collections.Generic;
using AiGodBridge.Core.MetaObjects;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.MetaObjects;

internal sealed class ReligionAdapter : MetaTypeAdapter
{
    public override string TypeName => "religion";

    public override IEnumerable<JObject> List()
    {
        foreach (var religion in MetaFormatting.AliveById(global::World.world.religions))
            yield return Summarize(religion);
    }

    public override JObject? Get(long id)
    {
        var religion = global::World.world.religions.get(id);
        if (religion == null || !religion.isAlive())
            return null;
        return MetaFormatting.Detail(Summarize(religion), MetaFormatting.TraitIds(religion.getTraitsAsStrings()), Extra(religion));
    }

    private static JObject Summarize(global::Religion religion) =>
        MetaFormatting.Summary(
            "religion",
            religion.getID(),
            religion.name,
            // Population: Religion.countUnits(), inherited from MetaObject, returns units.Count.
            religion.countUnits(),
            religion.data.created_time,
            MetaFormatting.TryColor(() => religion.getColor()));

    private static JObject Extra(global::Religion religion) =>
        new ExtraBuilder()
            .Id("founder_id", MetaFormatting.Link(null, religion.data.creator_id))
            .Text("founder_name", religion.data.creator_name)
            .Build();
}

internal sealed class CultureAdapter : MetaTypeAdapter
{
    public override string TypeName => "culture";

    public override IEnumerable<JObject> List()
    {
        foreach (var culture in MetaFormatting.AliveById(global::World.world.cultures))
            yield return Summarize(culture);
    }

    public override JObject? Get(long id)
    {
        var culture = global::World.world.cultures.get(id);
        if (culture == null || !culture.isAlive())
            return null;
        return MetaFormatting.Detail(Summarize(culture), MetaFormatting.TraitIds(culture.getTraitsAsStrings()), Extra(culture));
    }

    private static JObject Summarize(global::Culture culture) =>
        MetaFormatting.Summary(
            "culture",
            culture.getID(),
            culture.name,
            // Population: Culture.countUnits(), inherited from MetaObject, returns units.Count.
            culture.countUnits(),
            culture.data.created_time,
            MetaFormatting.TryColor(() => culture.getColor()));

    private static JObject Extra(global::Culture culture) =>
        new ExtraBuilder()
            .Id("founder_id", MetaFormatting.Link(null, culture.data.creator_id))
            .Text("founder_name", culture.data.creator_name)
            .Build();
}

internal sealed class LanguageAdapter : MetaTypeAdapter
{
    public override string TypeName => "language";

    public override IEnumerable<JObject> List()
    {
        foreach (var language in MetaFormatting.AliveById(global::World.world.languages))
            yield return Summarize(language);
    }

    public override JObject? Get(long id)
    {
        var language = global::World.world.languages.get(id);
        if (language == null || !language.isAlive())
            return null;
        return MetaFormatting.Detail(Summarize(language), MetaFormatting.TraitIds(language.getTraitsAsStrings()), Extra(language));
    }

    private static JObject Summarize(global::Language language) =>
        MetaFormatting.Summary(
            "language",
            language.getID(),
            language.name,
            // Population: Language.countUnits(), inherited from MetaObject, returns units.Count.
            language.countUnits(),
            language.data.created_time,
            MetaFormatting.TryColor(() => language.getColor()));

    private static JObject Extra(global::Language language) =>
        new ExtraBuilder()
            .Id("founder_id", MetaFormatting.Link(null, language.data.creator_id))
            .Text("founder_name", language.data.creator_name)
            .Build();
}

internal sealed class ClanAdapter : MetaTypeAdapter
{
    public override string TypeName => "clan";

    public override IEnumerable<JObject> List()
    {
        foreach (var clan in MetaFormatting.AliveById(global::World.world.clans))
            yield return Summarize(clan);
    }

    public override JObject? Get(long id)
    {
        var clan = global::World.world.clans.get(id);
        if (clan == null || !clan.isAlive())
            return null;
        return MetaFormatting.Detail(Summarize(clan), MetaFormatting.TraitIds(clan.getTraitsAsStrings()), Extra(clan));
    }

    private static JObject Summarize(global::Clan clan) =>
        MetaFormatting.Summary(
            "clan",
            clan.getID(),
            clan.name,
            // Population: Clan.countUnits(), inherited from MetaObject, returns units.Count.
            clan.countUnits(),
            clan.data.created_time,
            MetaFormatting.TryColor(() => clan.getColor()));

    private static JObject Extra(global::Clan clan) =>
        new ExtraBuilder()
            .Id("founder_id", MetaFormatting.Link(null, clan.data.founder_actor_id))
            .Id("chief_id", MetaFormatting.Link(null, clan.data.chief_id))
            .Build();
}

internal sealed class FamilyAdapter : MetaTypeAdapter
{
    public override string TypeName => "family";

    public override IEnumerable<JObject> List()
    {
        foreach (var family in MetaFormatting.AliveById(global::World.world.families))
            yield return Summarize(family);
    }

    public override JObject? Get(long id)
    {
        var family = global::World.world.families.get(id);
        if (family == null || !family.isAlive())
            return null;
        // Family has no trait list. The contract still requires the traits key.
        return MetaFormatting.Detail(Summarize(family), System.Array.Empty<string>(), Extra(family));
    }

    private static JObject Summarize(global::Family family) =>
        MetaFormatting.Summary(
            "family",
            family.getID(),
            family.name,
            // Population: Family.countUnits(), inherited from MetaObject, returns units.Count.
            family.countUnits(),
            family.data.created_time,
            MetaFormatting.TryColor(() => family.getColor()));

    private static JObject Extra(global::Family family) =>
        new ExtraBuilder()
            .Id("founder_id_1", MetaFormatting.Link(null, family.data.main_founder_id_1))
            .Id("founder_id_2", MetaFormatting.Link(null, family.data.main_founder_id_2))
            .Build();
}

internal sealed class SubspeciesAdapter : MetaTypeAdapter
{
    public override string TypeName => "subspecies";

    public override IEnumerable<JObject> List()
    {
        foreach (var subspecies in MetaFormatting.AliveById(global::World.world.subspecies))
            yield return Summarize(subspecies);
    }

    public override JObject? Get(long id)
    {
        var subspecies = global::World.world.subspecies.get(id);
        if (subspecies == null || !subspecies.isAlive())
            return null;
        return MetaFormatting.Detail(
            Summarize(subspecies), MetaFormatting.TraitIds(subspecies.getTraitsAsStrings()), Extra(subspecies));
    }

    private static JObject Summarize(global::Subspecies subspecies) =>
        MetaFormatting.Summary(
            "subspecies",
            subspecies.getID(),
            subspecies.name,
            // Population: Subspecies.countUnits(), inherited from MetaObject, returns units.Count.
            subspecies.countUnits(),
            subspecies.data.created_time,
            MetaFormatting.TryColor(() => subspecies.getColor()));

    private static JObject Extra(global::Subspecies subspecies) =>
        new ExtraBuilder()
            .Text("species_id", subspecies.data.species_id)
            .Id("parent_id", MetaFormatting.Link(null, subspecies.data.parent_subspecies))
            .Build();
}

internal sealed class AllianceAdapter : MetaTypeAdapter
{
    public override string TypeName => "alliance";

    public override IEnumerable<JObject> List()
    {
        foreach (var alliance in MetaFormatting.AliveById(global::World.world.alliances))
            yield return Summarize(alliance);
    }

    public override JObject? Get(long id)
    {
        var alliance = global::World.world.alliances.get(id);
        if (alliance == null || !alliance.isAlive())
            return null;
        return MetaFormatting.Detail(Summarize(alliance), System.Array.Empty<string>(), new ExtraBuilder().Build());
    }

    private static JObject Summarize(global::Alliance alliance) =>
        MetaFormatting.Summary(
            "alliance",
            alliance.getID(),
            alliance.name,
            // Population: Alliance.countUnits() overrides MetaObject and returns countPopulation().
            alliance.countUnits(),
            alliance.data.created_time,
            MetaFormatting.TryColor(() => alliance.getColor()));
}

internal sealed class ArmyAdapter : MetaTypeAdapter
{
    public override string TypeName => "army";

    public override IEnumerable<JObject> List()
    {
        foreach (var army in MetaFormatting.AliveById(global::World.world.armies))
            yield return Summarize(army);
    }

    public override JObject? Get(long id)
    {
        var army = global::World.world.armies.get(id);
        if (army == null || !army.isAlive())
            return null;
        return MetaFormatting.Detail(Summarize(army), System.Array.Empty<string>(), Extra(army));
    }

    private static JObject Summarize(global::Army army) =>
        MetaFormatting.Summary(
            "army",
            army.getID(),
            army.name,
            // Population: Army.countUnits(), inherited from MetaObject, returns units.Count.
            army.countUnits(),
            army.data.created_time,
            // getColor() calls getKingdom(), which can throw when the army has no city.
            MetaFormatting.TryColor(() => army.getColor()));

    private static JObject Extra(global::Army army) =>
        new ExtraBuilder()
            .Id("kingdom_id", MetaFormatting.Link(null, army.data.id_kingdom))
            .Id("captain_id", MetaFormatting.Link(null, army.data.id_captain))
            .Build();
}

internal sealed class KingdomAdapter : MetaTypeAdapter
{
    public override string TypeName => "kingdom";

    public override IEnumerable<JObject> List()
    {
        // Civilized kingdoms only. Wild kingdoms live on kingdoms_wild.
        foreach (var kingdom in MetaFormatting.AliveById(global::World.world.kingdoms))
            yield return Summarize(kingdom);
    }

    public override JObject? Get(long id)
    {
        var kingdom = global::World.world.kingdoms.get(id);
        if (kingdom == null || !kingdom.isAlive())
            return null;
        return MetaFormatting.Detail(Summarize(kingdom), MetaFormatting.TraitIds(kingdom.getTraitsAsStrings()), Extra(kingdom));
    }

    private static JObject Summarize(global::Kingdom kingdom) =>
        MetaFormatting.Summary(
            "kingdom",
            kingdom.getID(),
            kingdom.name,
            // Population: Kingdom.countUnits() overrides MetaObject and returns getPopulationPeople().
            kingdom.countUnits(),
            kingdom.data.created_time,
            MetaFormatting.TryColor(() => kingdom.getColor()));

    private static JObject Extra(global::Kingdom kingdom) =>
        new ExtraBuilder()
            // Read king and capital directly. Kingdom.hasKing() removes a dead king.
            .Id("king_id", MetaFormatting.Link(kingdom.king, kingdom.data.kingID))
            .Id("capital_city_id", MetaFormatting.Link(kingdom.capital, kingdom.data.capitalID))
            .Id("culture_id", MetaFormatting.Link(kingdom.culture, kingdom.data.id_culture))
            .Id("religion_id", MetaFormatting.Link(kingdom.religion, kingdom.data.id_religion))
            .Id("language_id", MetaFormatting.Link(kingdom.language, kingdom.data.id_language))
            .Build();
}

internal sealed class CityAdapter : MetaTypeAdapter
{
    public override string TypeName => "city";

    public override IEnumerable<JObject> List()
    {
        foreach (var city in MetaFormatting.AliveById(global::World.world.cities))
            yield return Summarize(city);
    }

    public override JObject? Get(long id)
    {
        var city = global::World.world.cities.get(id);
        if (city == null || !city.isAlive())
            return null;
        return MetaFormatting.Detail(Summarize(city), System.Array.Empty<string>(), Extra(city));
    }

    private static JObject Summarize(global::City city) =>
        MetaFormatting.Summary(
            "city",
            city.getID(),
            city.name,
            // Population: City.countUnits(), inherited from MetaObject, returns units.Count.
            // City.getPopulationPeople() returns that same count. Boats are stored separately.
            city.countUnits(),
            city.data.created_time,
            MetaFormatting.TryColor(() => city.kingdom == null ? null : city.getColor()));

    private static JObject Extra(global::City city) =>
        new ExtraBuilder()
            .Id("kingdom_id", MetaFormatting.Link(city.kingdom, city.data.kingdomID))
            .Id("leader_id", MetaFormatting.Link(city.leader, city.data.leaderID))
            .Build();
}
