using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Actors;

/// <summary>One row of <c>aigod_traits_list</c>: <c>{id, group, name}</c>.</summary>
public sealed class TraitInfo
{
    public TraitInfo(string id, string group, string name)
    {
        Id = id;
        Group = group;
        Name = name;
    }

    public string Id { get; }
    public string Group { get; }
    public string Name { get; }

    public JObject ToJson() => new()
    {
        ["id"] = Id,
        ["group"] = Group,
        ["name"] = Name,
    };
}

/// <summary>One row of <c>aigod_items_list</c>: <c>{id, slot, name}</c>.</summary>
public sealed class ItemInfo
{
    public ItemInfo(string id, string slot, string name)
    {
        Id = id;
        Slot = slot;
        Name = name;
    }

    public string Id { get; }
    public string Slot { get; }
    public string Name { get; }

    public JObject ToJson() => new()
    {
        ["id"] = Id,
        ["slot"] = Slot,
        ["name"] = Name,
    };
}

/// <summary>The <c>aigod_traits_list</c> result: <c>{traits: [...]}</c>.</summary>
public static class TraitCatalog
{
    public static JObject ToJson(IEnumerable<TraitInfo> traits) =>
        new() { ["traits"] = new JArray(traits.Select(trait => trait.ToJson())) };
}

/// <summary>The <c>aigod_items_list</c> result: <c>{items: [...]}</c>.</summary>
public static class ItemCatalog
{
    public static JObject ToJson(IEnumerable<ItemInfo> items) =>
        new() { ["items"] = new JArray(items.Select(item => item.ToJson())) };
}
