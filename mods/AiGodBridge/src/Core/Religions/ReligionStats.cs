using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using AiGodBridge.Core.MetaObjects;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Religions;

public static class ReligionStats
{
    public const int MaxLimit = 200;

    public static JObject Build(
        IEnumerable<(long Id, string? Name, string? ColorHex, int Followers)> religions,
        IEnumerable<long?> cityReligions,
        IEnumerable<long?> kingdomReligions,
        IEnumerable<(long? ReligionId, bool Standing, bool UnderConstruction)> temples,
        long? religionId,
        int limit,
        int offset)
    {
        if (religionId is long id)
        {
            religions = religions.Where(religion => religion.Id == id);
            // A direct lookup always returns its item.
            offset = 0;
        }

        var page = Paging.Apply(religions.OrderBy(religion => religion.Id), limit, offset);
        if (page.Items.Count == 0)
        {
            if (religionId is long missingId)
                throw ArgError.NotFound("religion", missingId);
            return MetaResults.Page(Array.Empty<JObject>(), page.HasMore);
        }

        var counts = page.Items.ToDictionary(religion => religion.Id, _ => new Counts());
        foreach (var cityReligion in cityReligions)
        {
            if (cityReligion is long cityReligionId && counts.TryGetValue(cityReligionId, out var count))
                count.Cities++;
        }

        foreach (var kingdomReligion in kingdomReligions)
        {
            if (kingdomReligion is long kingdomReligionId && counts.TryGetValue(kingdomReligionId, out var count))
                count.Kingdoms++;
        }

        foreach (var temple in temples)
        {
            if (temple.Standing && !temple.UnderConstruction
                && temple.ReligionId is long templeReligionId && counts.TryGetValue(templeReligionId, out var count))
                count.Temples++;
        }

        var items = new List<JObject>(page.Items.Count);
        foreach (var religion in page.Items)
        {
            var count = counts[religion.Id];
            var name = religion.Name?.Trim();
            items.Add(new JObject
            {
                ["religion_id"] = religion.Id,
                ["name"] = string.IsNullOrEmpty(name) ? religion.Id.ToString(CultureInfo.InvariantCulture) : name,
                ["color_hex"] = religion.ColorHex == null ? JValue.CreateNull() : new JValue(religion.ColorHex),
                ["followers"] = Math.Max(0, religion.Followers),
                ["cities"] = count.Cities,
                ["kingdoms"] = count.Kingdoms,
                ["temples"] = count.Temples,
            });
        }

        return MetaResults.Page(items, page.HasMore);
    }

    private sealed class Counts
    {
        public int Cities;
        public int Kingdoms;
        public int Temples;
    }
}
