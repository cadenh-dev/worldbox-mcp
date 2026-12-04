using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Game;
using AiGodBridge.Game.Diplomacy;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Diplomacy
{
    [AiGodCommand]
    internal sealed class WarsListCommand : AiGodCommandBase
    {
        public override string Name => "aigod_wars_list";
        public override string Description => "Lists active wars, one page at a time.";
        public override CommandCategory Category => CommandCategory.Read;
        public override JObject Schema => new SchemaBuilder()
            .Int("limit", 1, Paging.MaxLimit, required: false)
            .Int("offset", 0, int.MaxValue, required: false)
            .Build();

        public override object Execute(JObject args)
        {
            var world = DiplomacyWorld.Require();
            var wars = new List<global::War>();
            foreach (var war in world.wars.getActiveWars())
            {
                if (war != null && war.isAlive() && !war.hasEnded())
                    wars.Add(war);
            }

            wars.Sort((left, right) => left.id.CompareTo(right.id));
            var page = Paging.Apply(wars, args);
            var listed = new JArray();
            foreach (var war in page.Items)
                listed.Add(DiplomacyJson.War(war));
            return new JObject
            {
                ["wars"] = listed,
                ["has_more"] = page.HasMore,
            };
        }
    }
}
