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
        "Returns the map as a compact character grid. width and height are the map size in tiles. "
        + "Each character covers one cell. Rows run from the highest y to the lowest. "
        + "~ is water, . is empty, and ? is a value that did not fit in the 62-character legend.";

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
