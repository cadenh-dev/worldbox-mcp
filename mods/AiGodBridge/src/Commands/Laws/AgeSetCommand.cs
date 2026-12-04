using AiGodBridge.Core;
using AiGodBridge.Core.Laws;
using AiGodBridge.Game;
using AiGodBridge.Game.Laws;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Laws;

[AiGodCommand]
internal sealed class AgeSetCommand : AiGodCommandBase
{
    /// <summary>Longest age id the schema accepts; real ids are far shorter.</summary>
    private const int MaxIdLength = 64;

    public override string Name => "aigod_age_set";
    public override string Description =>
        "Puts a world age on the age wheel. `when=next` writes the slot after the current "
        + "age, so it starts when the current age ends; `when=now` also advances to it at "
        + "once, like the age window's next-age button. Returns {current_id, next_id}.";
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Str("age_id", MaxIdLength, required: true, minLength: 1)
        .Enum("when", AgeSchedule.WhenNames)
        .Build();

    public override object Execute(JObject args)
    {
        var ageId = Args.Str(args, "age_id", MaxIdLength, minLen: 1);
        var whenName = Args.Enum(args, "when", AgeSchedule.WhenNames);

        var manager = AgeClock.Require();
        var asset = AgeClock.Asset(ageId);
        var plan = AgeSchedule.Plan(AgeSchedule.ParseWhen(whenName), AgeClock.CurrentSlot(manager),
            AgeClock.SlotCount());
        AgeClock.Apply(manager, asset, plan);

        return LawResults.AgeChange(manager);
    }
}
