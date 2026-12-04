using AiGodBridge.Core;
using AiGodBridge.Core.Actors;
using AiGodBridge.Game;
using AiGodBridge.Game.Actors;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Actors;

/// <summary>
/// <c>aigod_items_list</c>: every equipment asset the game knows, with the slot it goes in.
/// Works without a world because the item library loads with the game.
/// </summary>
[AiGodCommand]
internal sealed class ItemsListCommand : AiGodCommandBase
{
    public override string Name => "aigod_items_list";

    public override string Description =>
        "Lists editor-visible equipment (weapons, helmets, armour, boots, rings, amulets) as id, "
        + "slot and display name. No world needed. Slot names match aigod_actor_get.equipment.";

    // Reads a catalog; nothing about the world changes.
    public override CommandCategory Category => CommandCategory.Discovery;

    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args) => ItemCatalog.ToJson(ActorCatalog.Items());
}
