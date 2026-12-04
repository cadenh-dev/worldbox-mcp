using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Laws;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Laws;

[AiGodCommand]
internal sealed class LawSetCommand : AiGodCommandBase
{
    /// <summary>Longest law id the schema accepts; real ids are far shorter.</summary>
    private const int MaxIdLength = 64;

    public override string Name => "aigod_law_set";
    public override string Description =>
        "Turns one world law on or off, the same way a click in the laws window does, "
        + "so the law's side effects run. Returns {id, enabled}. `world_law_cursed_world` "
        + "is premium-only, can never be turned off, and has permanent consequences: "
        + "without premium the game rejects it, and an off request is rejected too.";
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Str("law_id", MaxIdLength, required: true, minLength: 1)
        .Bool("enabled")
        .Build();

    public override object Execute(JObject args)
    {
        var lawId = Args.Str(args, "law_id", MaxIdLength, minLen: 1);
        var enabled = Args.Bool(args, "enabled");

        var laws = LawSwitches.Require();
        var asset = LawSwitches.Asset(lawId);
        var stored = LawSwitches.Set(laws, asset, enabled);

        return LawResults.Law(asset.id, stored);
    }
}
