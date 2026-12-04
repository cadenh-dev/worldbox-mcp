using AiGodBridge.Core;
using AiGodBridge.Core.Diplomacy;
using AiGodBridge.Game;
using AiGodBridge.Game.Diplomacy;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Diplomacy
{
    [AiGodCommand]
    internal sealed class AllianceCreateCommand : AiGodCommandBase
    {
        public override string Name => "aigod_alliance_create";
        public override string Description =>
            "Creates an alliance of exactly two civilized kingdoms that are not already allied.";
        public override CommandCategory Category => CommandCategory.Action;
        public override JObject Schema => new SchemaBuilder()
            .LongList("kingdom_ids", 1, long.MaxValue, maxItems: 2, minItems: 2)
            .Build();

        public override object Execute(JObject args)
        {
            var ids = Args.LongList(args, "kingdom_ids", 1, long.MaxValue, maxItems: 2, minItems: 2);
            var world = DiplomacyWorld.Require();
            var left = DiplomacyWorld.Kingdom(world, ids[0]);
            var right = DiplomacyWorld.Kingdom(world, ids[1]);
            DiplomacyWorld.Reject(DiplomacyRules.AllianceCreate(
                DiplomacyWorld.Check(world, left),
                DiplomacyWorld.Check(world, right)));

            var alliance = world.alliances.newAlliance(left, right);
            if (alliance == null)
                throw new WorldRejection("GAME_REJECTED", "alliance could not be created");
            return new JObject { ["alliance_id"] = alliance.id };
        }
    }
}
