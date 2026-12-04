using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Laws;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Laws;

[AiGodCommand]
internal sealed class AgeGetCommand : AiGodCommandBase
{
    public override string Name => "aigod_age_get";
    public override string Description =>
        "Reports the current world age, the age queued next on the age wheel, the game "
        + "seconds left in the current age, and whether the age clock is paused.";
    public override CommandCategory Category => CommandCategory.Read;
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        var manager = AgeClock.Require();
        return LawResults.AgeStatus(manager);
    }
}
