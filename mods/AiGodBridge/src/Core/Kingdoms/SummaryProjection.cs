using System;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Kingdoms;

/// <summary>
/// Projects a meta detail (CONTRACTS.md section 2.7) onto the summary keys, which
/// are also the result shape of the kingdom and city edits. The detail is built
/// by the g08 meta adapters, so the values match <c>aigod_meta_get</c> exactly.
/// </summary>
public static class SummaryProjection
{
    /// <summary>The keys of <c>MetaSummary</c>, in contract order.</summary>
    // MetaResults.Summary builds the object directly and exposes no shared key list.
    public static readonly string[] Keys =
    {
        "type",
        "id",
        "name",
        "population",
        "created_year",
        "color_hex",
    };

    public static JObject Project(JObject detail)
    {
        if (detail == null)
            throw new ArgumentNullException(nameof(detail));

        var summary = new JObject();
        foreach (var key in Keys)
        {
            var token = detail[key];
            if (token == null)
                throw new InvalidOperationException($"the meta detail has no '{key}' key");
            summary[key] = token.DeepClone();
        }

        return summary;
    }
}
