using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Diplomacy;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Diplomacy
{
    [AiGodCommand]
    internal sealed class AlliancesListCommand : AiGodCommandBase
    {
        public override string Name => "aigod_alliances_list";
        public override string Description => "Lists every living alliance and its kingdoms.";
        public override CommandCategory Category => CommandCategory.Read;
        public override JObject Schema => new SchemaBuilder().Build();

        public override object Execute(JObject args)
        {
            var world = DiplomacyWorld.Require();
            var alliances = new List<global::Alliance>();
            foreach (var alliance in world.alliances)
            {
                if (alliance != null && alliance.isAlive())
                    alliances.Add(alliance);
            }

            alliances.Sort((left, right) => left.id.CompareTo(right.id));
            var listed = new JArray();
            foreach (var alliance in alliances)
                listed.Add(DiplomacyJson.Alliance(alliance));
            return new JObject { ["alliances"] = listed };
        }
    }
}
