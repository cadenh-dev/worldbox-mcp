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
        var page = Paging.Apply(Enumerable.Range(0, 51), new JObject());
        Assert.Equal(Enumerable.Range(0, 50), page.Items);
        Assert.True(page.HasMore);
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
    [InlineData(500, false)]
    [InlineData(501, true)]
    public void AcceptsLimitOfFiveHundred(int itemCount, bool hasMore)
    {
        var source = Enumerable.Range(0, itemCount);
        var argsPage = Paging.Apply(source, new JObject { ["limit"] = 500 });
        var directPage = Paging.Apply(source, limit: 500);
        Assert.Equal(Enumerable.Range(0, 500), argsPage.Items);
        Assert.Equal(argsPage.Items, directPage.Items);
        Assert.Equal(hasMore, argsPage.HasMore);
        Assert.Equal(hasMore, directPage.HasMore);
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
