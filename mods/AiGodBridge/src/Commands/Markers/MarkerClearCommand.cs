using AiGodBridge.Core;
using AiGodBridge.Core.Markers;
using AiGodBridge.Game;
using AiGodBridge.Game.Markers;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Markers;

[AiGodCommand]
internal sealed class MarkerClearCommand : AiGodCommandBase
{
    public override string Name => "aigod_marker_clear";
    public override string Description =>
        "Removes one marker by id, or every marker when no id is given.";
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema => MarkerRequest.ClearSchema;

    public override object Execute(JObject args)
    {
        WorldGuard.RequireWorld();
        var id = MarkerRequest.ParseClear(args);
        return new JObject { ["cleared"] = MarkerService.Store.Clear(MarkerService.Now, id) };
    }
}
