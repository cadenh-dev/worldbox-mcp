using AiGodBridge.Core;
using AiGodBridge.Game;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Meta;

[AiGodCommand]
internal sealed class WorldTimeCommand : AiGodCommandBase
{
    public override string Name => "aigod_world_time";
    public override string Description => "Reports the loaded world's year, simulation time, age, pause, and speed.";
    public override CommandCategory Category => CommandCategory.Read;
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld(out var ageId);
        var gameTime = world.getCurWorldTime();
        return new JObject
        {
            ["year"] = global::Date.getYear(gameTime),
            ["game_time"] = gameTime,
            ["age_id"] = ageId,
            // This is the explicit pause flag.
            ["paused"] = global::Config.paused,
            ["speed_id"] = new JValue(global::Config.time_scale_asset?.id),
        };
    }
}
