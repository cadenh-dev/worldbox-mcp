using AiGodBridge.Core;
using AiGodBridge.Core.MetaObjects;
using AiGodBridge.Game;
using AiGodBridge.Game.MetaObjects;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.MetaObjects;

[AiGodCommand]
internal sealed class MetaListCommand : AiGodCommandBase
{
    public override string Name => "aigod_meta_list";

    public override string Description =>
        "Lists one kind of meta object: religion, culture, language, clan, family, subspecies, alliance, army, kingdom, or city.";

    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Enum("type", MetaKinds.All)
        .Int("limit", 1, Paging.MaxLimit, required: false)
        .Int("offset", 0, int.MaxValue, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        WorldGuard.RequireWorld();
        var type = Args.Enum(args, "type", MetaKinds.All);
        var page = Paging.Apply(MetaCatalog.For(type).List(), args);
        return MetaResults.Page(page.Items, page.HasMore);
    }
}
