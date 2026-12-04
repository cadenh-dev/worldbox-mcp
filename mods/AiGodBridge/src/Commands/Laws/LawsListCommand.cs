using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Laws;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Laws;

[AiGodCommand]
internal sealed class LawsListCommand : AiGodCommandBase
{
    public override string Name => "aigod_laws_list";
    public override string Description =>
        "Lists every world law of the loaded world with its on/off switch, in the order of "
        + "the laws window. Includes laws with their own special button (the cursed world "
        + "law), which the window shows outside the category grid.";
    public override CommandCategory Category => CommandCategory.Read;
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        var laws = LawSwitches.Require();
        var items = new JArray();
        foreach (var asset in LawSwitches.Catalog())
        {
            items.Add(new JObject
            {
                ["id"] = asset.id,
                ["enabled"] = laws.isEnabled(asset.id),
            });
        }

        return new JObject { ["laws"] = items };
    }
}
