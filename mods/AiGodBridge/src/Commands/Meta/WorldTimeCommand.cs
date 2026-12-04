using AiGodBridge.Core;
using AiGodBridge.Game;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Commands.Meta;

[AiGodCommand]
internal sealed class WorldTimeCommand : AiGodCommandBase
{
    public override string Name => "aigod_world_time";
    public override string Description => "Reports the loaded world's year, simulation time, age, pause, and speed.";
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        return new JObject
        {
            ["year"] = Date.getCurrentYear(),
            ["game_time"] = world.getCurWorldTime(),
            ["age_id"] = world.era_manager.getCurrentAge()?.id,
            ["paused"] = Config.paused,
            ["speed_id"] = Config.time_scale_asset?.id,
        };
    }
}
