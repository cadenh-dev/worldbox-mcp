using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Diplomacy;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Diplomacy
{
    [AiGodCommand]
    internal sealed class AllianceDissolveCommand : AiGodCommandBase
    {
        public override string Name => "aigod_alliance_dissolve";
        public override string Description => "Dissolves one alliance.";
        public override CommandCategory Category => CommandCategory.Action;
        public override JObject Schema => new SchemaBuilder()
            .Long("alliance_id", 1, long.MaxValue)
            .Build();

        public override object Execute(JObject args)
        {
            var allianceId = Args.Long(args, "alliance_id", 1, long.MaxValue);
            var world = DiplomacyWorld.Require();
            var alliance = DiplomacyWorld.Alliance(world, allianceId);
            world.alliances.dissolveAlliance(alliance);
            return new JObject { ["dissolved"] = true };
        }
    }
}
