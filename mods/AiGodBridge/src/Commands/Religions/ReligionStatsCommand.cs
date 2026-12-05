using AiGodBridge.Core;
using AiGodBridge.Core.Religions;
using AiGodBridge.Game;
using AiGodBridge.Game.Religions;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Religions;

[AiGodCommand]
internal sealed class ReligionStatsCommand : AiGodCommandBase
{
    public override string Name => "aigod_religion_stats";
    public override string Description => "Lists followers, cities, kingdoms and finished temples by religion.";
    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Long("religion_id", long.MinValue, long.MaxValue, required: false)
        .Int("limit", 1, ReligionStats.MaxLimit, required: false)
        .Int("offset", 0, int.MaxValue, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        WorldGuard.RequireWorld();
        var religionId = Args.OptionalLong(args, "religion_id", long.MinValue, long.MaxValue);
        var limit = Args.Int(args, "limit", 1, ReligionStats.MaxLimit, Paging.DefaultLimit);
        var offset = Args.Int(args, "offset", 0, int.MaxValue, 0);
        return ReligionStatsReader.Read(global::World.world, religionId, limit, offset);
    }
}
