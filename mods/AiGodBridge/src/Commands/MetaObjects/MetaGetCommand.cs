using AiGodBridge.Core;
using AiGodBridge.Core.MetaObjects;
using AiGodBridge.Game;
using AiGodBridge.Game.MetaObjects;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.MetaObjects;

[AiGodCommand]
internal sealed class MetaGetCommand : AiGodCommandBase
{
    public override string Name => "aigod_meta_get";

    public override string Description =>
        "Reads one meta object, including its traits and a few type-specific facts.";

    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Enum("type", MetaKinds.All)
        .Long("id", 0, long.MaxValue)
        .Build();

    public override object Execute(JObject args)
    {
        WorldGuard.RequireWorld();
        var type = Args.Enum(args, "type", MetaKinds.All);
        var id = Args.Long(args, "id", 0, long.MaxValue);
        var detail = MetaCatalog.For(type).Get(id);
        if (detail == null)
            throw ArgError.NotFound(type, id);
        return detail;
    }
}
