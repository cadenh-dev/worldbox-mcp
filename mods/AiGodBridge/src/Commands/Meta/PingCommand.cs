using AiGodBridge.Core;
using AiGodBridge.Game;
using Newtonsoft.Json.Linq;
using UnityEngine;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Meta;

[AiGodCommand]
internal sealed class PingCommand : AiGodCommandBase
{
    public override string Name => "aigod_ping";
    public override string Description => "Reports the plugin version, game version, and whether a world is loaded.";
    public override CommandCategory Category => CommandCategory.Meta;
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.LoadedWorld();
        return new JObject
        {
            ["plugin_version"] = AiGodBridgePlugin.Version,
            ["game_version"] = Application.version,
            ["world_loaded"] = world != null,
            ["year"] = world != null
                ? new JValue(global::Date.getYear(world.getCurWorldTime()))
                : JValue.CreateNull(),
        };
    }
}
