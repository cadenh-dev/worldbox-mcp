using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.MetaObjects;

public static class MetaResults
{
    public const int MaxExtraKeys = 15;

    public static JObject Summary(
        string type, long id, string name, int population, int createdYear, string? colorHex)
    {
        return new JObject
        {
            ["type"] = type,
            ["id"] = id,
            ["name"] = name,
            ["population"] = population,
            ["created_year"] = createdYear,
            ["color_hex"] = colorHex == null ? JValue.CreateNull() : new JValue(colorHex),
        };
    }

    public static JObject Detail(JObject summary, IReadOnlyList<string> traits, JObject extra)
    {
        if (summary == null)
            throw new ArgumentNullException(nameof(summary));
        if (traits == null)
            throw new ArgumentNullException(nameof(traits));
        if (extra == null)
            throw new ArgumentNullException(nameof(extra));
        if (extra.Count > MaxExtraKeys)
            throw new InvalidOperationException(
                $"extra has {extra.Count} keys; the maximum is {MaxExtraKeys}.");

        var detail = (JObject)summary.DeepClone();
        var traitArray = new JArray();
        foreach (var trait in traits)
            traitArray.Add(trait);
        detail["traits"] = traitArray;
        detail["extra"] = extra.DeepClone();
        return detail;
    }

    public static JObject Page(IReadOnlyList<JObject> items, bool hasMore)
    {
        if (items == null)
            throw new ArgumentNullException(nameof(items));

        var array = new JArray();
        foreach (var item in items)
            array.Add(item.DeepClone());
        return new JObject
        {
            ["items"] = array,
            ["has_more"] = hasMore,
        };
    }

    public static JObject Family(IReadOnlyList<FamilyMember> nodes, IReadOnlyList<FamilyEdge> edges)
    {
        if (nodes == null)
            throw new ArgumentNullException(nameof(nodes));
        if (edges == null)
            throw new ArgumentNullException(nameof(edges));

        var nodeArray = new JArray();
        foreach (var node in nodes)
        {
            nodeArray.Add(new JObject
            {
                ["actor_id"] = node.ActorId,
                ["name"] = node.Name,
                ["alive"] = node.Alive,
                ["is_king"] = node.IsKing,
                ["kingdom_id"] = node.KingdomId is long kingdomId
                    ? new JValue(kingdomId)
                    : JValue.CreateNull(),
            });
        }

        var edgeArray = new JArray();
        foreach (var edge in edges)
        {
            edgeArray.Add(new JObject
            {
                ["parent_id"] = edge.ParentId,
                ["child_id"] = edge.ChildId,
            });
        }

        return new JObject
        {
            ["nodes"] = nodeArray,
            ["edges"] = edgeArray,
        };
    }
}

public sealed class ExtraBuilder
{
    private readonly JObject _extra = new();

    public ExtraBuilder Id(string key, long? value)
    {
        _extra[key] = value is long id ? new JValue(id) : JValue.CreateNull();
        return this;
    }

    public ExtraBuilder Text(string key, string? value)
    {
        var text = value == null ? "" : value.Trim();
        if (text.Length == 0)
            _extra[key] = JValue.CreateNull();
        else
            _extra[key] = new JValue(text);
        return this;
    }

    public JObject Build()
    {
        if (_extra.Count > MetaResults.MaxExtraKeys)
            throw new InvalidOperationException(
                $"extra has {_extra.Count} keys; the maximum is {MetaResults.MaxExtraKeys}.");
        return _extra;
    }
}
