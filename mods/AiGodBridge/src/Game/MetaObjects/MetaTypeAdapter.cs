using System.Collections.Generic;
using AiGodBridge.Core;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.MetaObjects;

internal abstract class MetaTypeAdapter
{
    public abstract string TypeName { get; }

    public abstract IEnumerable<JObject> List();

    public abstract JObject? Get(long id);
}

internal static class MetaCatalog
{
    private static readonly MetaTypeAdapter[] Adapters =
    {
        new ReligionAdapter(),
        new CultureAdapter(),
        new LanguageAdapter(),
        new ClanAdapter(),
        new FamilyAdapter(),
        new SubspeciesAdapter(),
        new AllianceAdapter(),
        new ArmyAdapter(),
        new KingdomAdapter(),
        new CityAdapter(),
    };

    public static MetaTypeAdapter For(string type)
    {
        foreach (var adapter in Adapters)
        {
            if (adapter.TypeName == type)
                return adapter;
        }

        throw new ArgError("type", "must be a meta type");
    }
}
