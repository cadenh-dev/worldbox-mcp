using System.Linq;
using AiGodBridge.Core;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests;

public sealed class PagingTests
{
    [Fact]
    public void DefaultsToFirstFiftyItems()
    {
        var (items, hasMore) = Paging.Apply(Enumerable.Range(0, 51), new JObject());
        Assert.Equal(Enumerable.Range(0, 50), items);
        Assert.True(hasMore);
    }

    [Theory]
    [InlineData(1, 2, true)]
    [InlineData(2, 2, false)]
    [InlineData(4, 0, false)]
    [InlineData(5, 0, false)]
    [InlineData(int.MaxValue, 0, false)]
    public void ReturnsPageAndIndicatesRemainingItems(int offset, int count, bool hasMore)
    {
        var page = Paging.Apply(Enumerable.Range(0, 4), new JObject { ["limit"] = 2, ["offset"] = offset });
        Assert.Equal(Enumerable.Range(0, 4).Skip(offset).Take(count), page.Items);
        Assert.Equal(hasMore, page.HasMore);
    }

    [Theory]
    [InlineData(0, 0, "limit")]
    [InlineData(501, 0, "limit")]
    [InlineData(1, -1, "offset")]
    public void RejectsOutOfRangePagination(int limit, int offset, string field)
    {
        var source = Enumerable.Empty<int>();
        Assert.Equal(field, Assert.Throws<ArgError>(() => Paging.Apply(source, limit, offset)).Field);
        var args = new JObject { ["limit"] = limit, ["offset"] = offset };
        Assert.Equal(field, Assert.Throws<ArgError>(() => Paging.Apply(source, args)).Field);
    }
}
