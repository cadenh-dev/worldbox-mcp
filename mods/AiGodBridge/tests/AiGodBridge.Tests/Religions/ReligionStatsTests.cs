using AiGodBridge.Core;
using AiGodBridge.Core.Religions;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Religions;

public sealed class ReligionStatsTests
{
    [Fact]
    public void CountsCitiesKingdomsAndFinishedTemplesForTheirOwnReligions()
    {
        var result = Build();
        var items = Assert.IsType<JArray>(result["items"]);

        Assert.Collection(items, item =>
        {
            Assert.Equal(3L, (long)item["religion_id"]!);
            Assert.Equal("Sun Faith", (string?)item["name"]);
            Assert.Equal("#FFCC00", (string?)item["color_hex"]);
            Assert.Equal(12, (int)item["followers"]!);
            Assert.Equal(2, (int)item["cities"]!);
            Assert.Equal(1, (int)item["kingdoms"]!);
            Assert.Equal(2, (int)item["temples"]!);
        }, item =>
        {
            Assert.Equal(9L, (long)item["religion_id"]!);
            Assert.Equal("Moon Faith", (string?)item["name"]);
            Assert.Equal(JTokenType.Null, item["color_hex"]!.Type);
            Assert.Equal(6, (int)item["followers"]!);
            Assert.Equal(1, (int)item["cities"]!);
            Assert.Equal(0, (int)item["kingdoms"]!);
            Assert.Equal(1, (int)item["temples"]!);
        });
        Assert.False((bool)result["has_more"]!);
    }

    [Theory]
    [InlineData(0, 3, true)]
    [InlineData(1, 9, false)]
    public void PagesInReligionIdOrder(int offset, long expectedId, bool hasMore)
    {
        var result = Build(limit: 1, offset: offset);

        var item = Assert.Single(Assert.IsType<JArray>(result["items"]));
        Assert.Equal(expectedId, (long)item["religion_id"]!);
        Assert.Equal(hasMore, (bool)result["has_more"]!);
    }

    [Fact]
    public void OffsetPastLastReligionReturnsAnEmptyPage()
    {
        var result = Build(limit: 1, offset: 2);

        Assert.Empty(Assert.IsType<JArray>(result["items"]));
        Assert.False((bool)result["has_more"]!);
    }

    [Fact]
    public void FilterReturnsOneReligionEvenWithAnOffset()
    {
        var result = Build(religionId: 9, limit: 1, offset: 10);

        var item = Assert.Single(Assert.IsType<JArray>(result["items"]));
        Assert.Equal(9L, (long)item["religion_id"]!);
        Assert.Equal(1, (int)item["temples"]!);
        Assert.False((bool)result["has_more"]!);
    }

    [Fact]
    public void RejectsAnUnknownReligion()
    {
        var error = Assert.Throws<ArgError>(() => Build(religionId: 99));

        Assert.Equal("religion 99 not found", error.Message);
    }

    private static JObject Build(long? religionId = null, int limit = Paging.DefaultLimit, int offset = 0) =>
        ReligionStats.Build(
            new (long, string?, string?, int)[] { (9, "Moon Faith", null, 6), (3, "Sun Faith", "#FFCC00", 12) },
            new long?[] { 3, null, 9, 3, 99 },
            new long?[] { null, 3, 99 },
            new (long?, bool, bool)[]
            {
                (3, true, false),
                (9, true, false),
                (3, true, false),
                (9, false, false), // Ruins.
                (3, true, true), // Construction site.
                (null, true, false), // City without a religion, or no city.
                (99, true, false), // No living religion with this id.
            },
            religionId, limit, offset);
}
