using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core;

public readonly struct PageResult<T>
{
    public PageResult(IReadOnlyList<T> items, bool hasMore)
    {
        Items = items;
        HasMore = hasMore;
    }

    public IReadOnlyList<T> Items { get; }
    public bool HasMore { get; }
}

public static class Paging
{
    public const int DefaultLimit = 50;
    public const int MaxLimit = 500;

    public static PageResult<T> Apply<T>(IEnumerable<T> items, JObject args) =>
        Apply(items, Args.Int(args, "limit", 1, MaxLimit, DefaultLimit),
            Args.Int(args, "offset", 0, int.MaxValue, 0));

    public static PageResult<T> Apply<T>(
        IEnumerable<T> items, int limit = DefaultLimit, int offset = 0)
    {
        if (limit < 1 || limit > MaxLimit)
            throw new ArgError("limit", $"must be between 1 and {MaxLimit}");
        if (offset < 0)
            throw new ArgError("offset", "must be non-negative");

        var page = items.Skip(offset).Take(limit + 1).ToList();
        var hasMore = page.Count > limit;
        if (hasMore)
            page.RemoveAt(limit);

        return new PageResult<T>(page, hasMore);
    }
}
