using AiGodBridge.Core;
using AiGodBridge.Core.Markers;
using AiGodBridge.Game;
using AiGodBridge.Game.Markers;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Markers;

[AiGodCommand]
internal sealed class MarkerShowCommand : AiGodCommandBase
{
    public override string Name => "aigod_marker_show";
    public override string Description =>
        "Shows a temporary sigil, text label or speech bubble on the map, at a tile or following an actor.";
    // The marker is an overlay, not a change to the world.
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema => MarkerRequest.ShowSchema;

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var request = MarkerRequest.Parse(args);
        if (request.ActorId is long actorId)
        {
            // A dead actor counts as missing, as in every actor command.
            var actor = world.units.get(actorId);
            if (actor == null || !actor.isAlive())
                throw ArgError.NotFound("actor", actorId);
        }
        else if (world.GetTile(request.X!.Value, request.Y!.Value) == null)
        {
            var width = global::MapBox.width;
            var height = global::MapBox.height;
            throw new WorldRejection("OUT_OF_BOUNDS",
                $"({request.X}, {request.Y}) is outside the {width}x{height} map");
        }

        if (MarkerService.Renderer == null)
            throw new WorldRejection("GAME_REJECTED", "marker renderer is not running");

        var id = MarkerService.Store.Add(request, MarkerService.Now);
        return new JObject { ["marker_id"] = id };
    }
}
