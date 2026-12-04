using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.MapGrid;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.MapGrid;

[AiGodCommand]
internal sealed class MapGridCommand : AiGodCommandBase
{
    private static readonly string[] Layers = { "terrain", "kingdom", "biome" };

    public override string Name => "aigod_map_grid";

    public override string Description =>
        "Width and height are tiles. "
        + "Rows run from the highest y band down, and column c spans x=c*cell through "
        + "c*cell+cell-1, clipped at the map edge. "
        + "~ is water on every layer, . is unclaimed land or missing biome, "
        + "and ? marks values beyond the 62-entry legend.";

    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Int("cell", 2, 32, required: false)
        .Enum("layer", Layers)
        .Build();

    public override object Execute(JObject args)
    {
        var cell = Args.Int(args, "cell", 2, 32, 8);
        var layer = Args.Enum(args, "layer", Layers);
        var world = WorldGuard.RequireWorld();
        return MapGridReader.Read(world, layer, cell);
    }
}
