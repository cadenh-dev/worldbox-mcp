using AiGodBridge.Core;
using AiGodBridge.Core.Diplomacy;
using AiGodBridge.Game;
using AiGodBridge.Game.Diplomacy;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Diplomacy
{
    [AiGodCommand]
    internal sealed class WarStartCommand : AiGodCommandBase
    {
        public override string Name => "aigod_war_start";
        public override string Description =>
            "Starts a war between two civilized kingdoms that are not already at war.";
        public override CommandCategory Category => CommandCategory.Action;
        public override JObject Schema => new SchemaBuilder()
            .Long("attacker_kingdom_id", 1, long.MaxValue)
            .Long("defender_kingdom_id", 1, long.MaxValue)
            .Str("type_id", 64, required: false, minLength: 1)
            .Build();

        public override object Execute(JObject args)
        {
            var attackerId = Args.Long(args, "attacker_kingdom_id", 1, long.MaxValue);
            var defenderId = Args.Long(args, "defender_kingdom_id", 1, long.MaxValue);
            var typeId = Args.Str(args, "type_id", 64, "normal", 1);
            var world = DiplomacyWorld.Require();
            var attacker = DiplomacyWorld.Kingdom(world, attackerId);
            var defender = DiplomacyWorld.Kingdom(world, defenderId);
            DiplomacyWorld.Reject(DiplomacyRules.WarStart(
                DiplomacyWorld.Check(world, attacker),
                DiplomacyWorld.Check(world, defender),
                DiplomacyWorld.AlreadyAtWar(world, attacker.id, defender.id)));

            var type = DiplomacyWorld.WarType(typeId);
            if (type.total_war)
                throw new WorldRejection("GAME_REJECTED", $"war type '{typeId}' is a total war and takes no defender");

            var war = world.diplomacy.startWar(attacker, defender, type, true);
            if (war == null)
            {
                var reason = attacker.id == defender.id
                    ? "kingdoms must be different"
                    : $"kingdoms {attacker.id} and {defender.id} are already at war as the main sides";
                throw new WorldRejection("GAME_REJECTED", reason);
            }
            return new JObject { ["war_id"] = war.id };
        }
    }
}
