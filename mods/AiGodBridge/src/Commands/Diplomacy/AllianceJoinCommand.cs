using AiGodBridge.Core;
using AiGodBridge.Core.Diplomacy;
using AiGodBridge.Game;
using AiGodBridge.Game.Diplomacy;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Diplomacy
{
    [AiGodCommand]
    internal sealed class AllianceJoinCommand : AiGodCommandBase
    {
        public override string Name => "aigod_alliance_join";
        public override string Description => "Adds one civilized kingdom to an alliance.";
        public override CommandCategory Category => CommandCategory.Action;
        public override JObject Schema => new SchemaBuilder()
            .Long("alliance_id", 1, long.MaxValue)
            .Long("kingdom_id", 1, long.MaxValue)
            .Build();

        public override object Execute(JObject args)
        {
            var allianceId = Args.Long(args, "alliance_id", 1, long.MaxValue);
            var kingdomId = Args.Long(args, "kingdom_id", 1, long.MaxValue);
            var world = DiplomacyWorld.Require();
            var alliance = DiplomacyWorld.Alliance(world, allianceId);
            var kingdom = DiplomacyWorld.Kingdom(world, kingdomId);
            var members = DiplomacyWorld.Ids(alliance.kingdoms_list);
            var alreadyMember = false;
            for (var i = 0; i < members.Length; i++)
            {
                if (members[i] == kingdom.id)
                    alreadyMember = true;
            }

            DiplomacyWorld.Reject(DiplomacyRules.AllianceJoin(
                DiplomacyWorld.Check(world, kingdom), alliance.id, alreadyMember));
            if (!alliance.join(kingdom, true, false))
                throw new WorldRejection("GAME_REJECTED", DiplomacyRules.JoinRefused(kingdom.id, alliance.id));

            return new JObject { ["kingdom_ids"] = DiplomacyJson.Longs(DiplomacyWorld.Ids(alliance.kingdoms_list)) };
        }
    }
}
