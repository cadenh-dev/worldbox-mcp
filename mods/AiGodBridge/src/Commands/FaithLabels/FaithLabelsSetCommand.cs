using AiGodBridge.Core;
using AiGodBridge.Core.FaithLabels;
using AiGodBridge.Game;
using AiGodBridge.Game.FaithLabels;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.FaithLabels;

[AiGodCommand]
internal sealed class FaithLabelsSetCommand : AiGodCommandBase
{
    public override string Name => "aigod_faith_labels_set";
    public override string Description => "Replaces all patron god and worshipper labels.";
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema => new()
    {
        ["type"] = "object",
        ["properties"] = new JObject
        {
            ["kingdoms"] = MapSchema(),
            ["religions"] = MapSchema(),
        },
        ["additionalProperties"] = false,
    };

    public override object Execute(JObject args)
    {
        WorldGuard.RequireWorld();
        var (kingdoms, religions) = FaithLabelWindows.Replace(args);
        return new JObject { ["kingdoms"] = kingdoms, ["religions"] = religions };
    }

    private static JObject MapSchema() => new()
    {
        ["type"] = "object",
        ["propertyNames"] = new JObject { ["pattern"] = "^[0-9]*[1-9][0-9]*$" },
        ["additionalProperties"] = new JObject { ["type"] = "string" },
        ["maxProperties"] = FaithLabelStore.MaxEntries,
        ["default"] = new JObject(),
    };
}
