using System.Collections.Generic;
using System.Linq;
using AiGodBridge.Core;
using AiGodBridge.Core.Chronicle;
using AiGodBridge.Game;
using AiGodBridge.Game.Chronicle;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Chronicle;

[AiGodCommand]
internal sealed class EventsSinceCommand : AiGodCommandBase
{
    public override string Name => "aigod_events_since";
    public override string Description => "Reads Chronicle events after a sequence number.";
    public override CommandCategory Category => CommandCategory.Read;
    public override bool RequiresMainThread => false;
    public override JObject Schema => new SchemaBuilder()
        .Long("cursor", 0, long.MaxValue, required: false)
        .Int("limit", 1, 1000, required: false)
        .Property("types", new JObject
        {
            ["type"] = "array", ["items"] = new JObject { ["type"] = "string" },
        }, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        foreach (var property in args.Properties())
            if (property.Name is not ("cursor" or "limit" or "types"))
                throw new ArgError(property.Name, "unknown argument");
        var cursor = Args.Long(args, "cursor", 0, long.MaxValue, 0);
        var limit = Args.Int(args, "limit", 1, 1000, 200);
        var types = Args.OptionalStrList(args, "types");
        EventPage page = ChronicleState.Ring.Since(cursor, limit, types == null ? null : new HashSet<string>(types));
        return new Dictionary<string, object?>
        {
            ["events"] = page.Events.Select(entry => entry.ToResult()).ToList(),
            ["next_cursor"] = page.NextCursor,
            ["dropped"] = page.Dropped,
        };
    }
}
