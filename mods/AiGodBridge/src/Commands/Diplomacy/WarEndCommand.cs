using AiGodBridge.Core;
using AiGodBridge.Core.Diplomacy;
using AiGodBridge.Game;
using AiGodBridge.Game.Diplomacy;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Diplomacy
{
    [AiGodCommand]
    internal sealed class WarEndCommand : AiGodCommandBase
    {
        public override string Name => "aigod_war_end";
        public override string Description => "Ends one war and records attackers, defenders, or nobody as the winner.";
        public override CommandCategory Category => CommandCategory.Action;
        public override JObject Schema => new SchemaBuilder()
            .Long("war_id", 1, long.MaxValue)
            .Enum("winner", WarWinners.Allowed)
            .Build();

        public override object Execute(JObject args)
        {
            var warId = Args.Long(args, "war_id", 1, long.MaxValue);
            var winner = Args.Enum(args, "winner", WarWinners.Allowed);
            var world = DiplomacyWorld.Require();
            var war = DiplomacyWorld.War(world, warId);
            if (!war.isAlive() || war.hasEnded())
                throw new WorldRejection("GAME_REJECTED", $"war {warId} has already ended");

            world.wars.endWar(war, ToWinner(winner));
            return new JObject { ["ended"] = true };
        }

        private static global::WarWinner ToWinner(string winner) => winner switch
        {
            WarWinners.Attackers => global::WarWinner.Attackers,
            WarWinners.Defenders => global::WarWinner.Defenders,
            _ => global::WarWinner.Nobody,
        };
    }
}
