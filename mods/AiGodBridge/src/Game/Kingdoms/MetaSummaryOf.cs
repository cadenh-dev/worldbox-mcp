using System;
using AiGodBridge.Core.Kingdoms;
using AiGodBridge.Game.MetaObjects;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.Kingdoms;

/// <summary>
/// The <c>MetaSummary</c> of one kingdom or city. The values come from the g08
/// meta adapters (<c>src/Game/MetaObjects</c>), so a rename or recolor reports the
/// same population, creation year and color that <c>aigod_meta_get</c> does.
/// </summary>
internal static class MetaSummaryOf
{
    public static JObject Kingdom(long id) => Summary("kingdom", id);

    public static JObject City(long id) => Summary("city", id);

    private static JObject Summary(string type, long id)
    {
        var detail = MetaCatalog.For(type).Get(id)
            ?? throw new InvalidOperationException(
                FormattableString.Invariant($"{type} {id} disappeared before it could be read"));
        // Drop traits and extra: the edit commands return a plain MetaSummary.
        return SummaryProjection.Project(detail);
    }
}
