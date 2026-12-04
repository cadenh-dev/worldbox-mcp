using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Ui;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Ui;

[AiGodCommand]
internal sealed class UiGetCommand : AiGodCommandBase
{
    public override string Name => "aigod_ui_get";
    public override string Description => "Read main UI visibility and all map layers.";
    public override CommandCategory Category => CommandCategory.Read;
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        WorldGuard.RequireWorld();
        if (args.HasValues)
            throw new ArgError("args", "expected no arguments");
        return UiState.Snapshot();
    }
}
