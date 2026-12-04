using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using AiGodBridge.Core.MetaObjects;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.MetaObjects;

internal static class MetaFormatting
{
    public static IEnumerable<T> AliveById<T>(IEnumerable<T> items) where T : global::NanoObject =>
        items.Where(item => item != null && item.isAlive()).OrderBy(item => item.getID());

    public static long? Link(global::NanoObject? target, long storedId)
    {
        if (target != null)
            return target.getID();
        return storedId != -1L ? storedId : null;
    }

    public static string? TryColor(Func<global::ColorAsset?> read)
    {
        try
        {
            return ColorHex.Normalize(read()?.color_main);
        }
        catch (Exception error) when (error is NullReferenceException
            or IndexOutOfRangeException
            or ArgumentOutOfRangeException
            or NotImplementedException)
        {
            return null;
        }
    }

    public static IReadOnlyList<string> TraitIds(IEnumerable<string>? traits)
    {
        if (traits == null)
            return Array.Empty<string>();
        return traits.Where(trait => !string.IsNullOrEmpty(trait)).ToArray();
    }

    public static JObject Summary(
        string type, long id, string? name, int population, double createdTime, string? colorHex)
    {
        var trimmed = name == null ? "" : name.Trim();
        var displayName = trimmed.Length == 0
            ? id.ToString(CultureInfo.InvariantCulture)
            : trimmed;
        return MetaResults.Summary(
            type,
            id,
            displayName,
            population,
            global::Date.getYear(createdTime),
            ColorHex.Normalize(colorHex));
    }

    public static JObject Detail(JObject summary, IReadOnlyList<string> traits, JObject extra) =>
        MetaResults.Detail(summary, traits, extra);
}
