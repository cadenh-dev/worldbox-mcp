using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Core.Plots;
using AiGodBridge.Game;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Plots;

/// <summary>
/// Every plot type the game knows, with its group. Reads the asset library, so
/// it works with no world (CONTRACTS.md §2.6). Order is the id ascending, which
/// is stable across builds; the library's own order is the load order.
/// </summary>
[AiGodCommand]
internal sealed class PlotTypesListCommand : AiGodCommandBase
{
    public override string Name => "aigod_plot_types_list";
    public override string Description =>
        "Lists every plot type id with its group (diplomacy, culture, religion, language, "
        + "rites_wrathful, rites_summoning, rites_merciful, rites_various, plots_others), "
        + "sorted by id. Template assets are not types and are left out.";
    public override CommandCategory Category => CommandCategory.Discovery;
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        // The catalog is loaded before any world exists, so no world guard here.
        var library = global::AssetManager.plots_library;
        var entries = new JArray();
        if (library != null)
        {
            var groups = new Dictionary<string, string?>();
            foreach (var asset in library.list)
            {
                if (asset == null || asset.isTemplateAsset() || groups.ContainsKey(asset.id))
                    continue;
                groups[asset.id] = asset.group_id;
            }

            foreach (var id in PlotTypeCatalog.SortedIds(groups.Keys))
            {
                entries.Add(
                    new JObject
                    {
                        ["id"] = id,
                        ["group"] = PlotTypeCatalog.GroupOf(groups[id]),
                    });
            }
        }

        return new JObject { ["plot_types"] = entries };
    }
}
