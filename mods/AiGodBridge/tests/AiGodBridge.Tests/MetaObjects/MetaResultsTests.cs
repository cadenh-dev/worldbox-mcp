using AiGodBridge.Core.MetaObjects;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.MetaObjects;

public sealed class MetaResultsTests
{
    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("red")]
    [InlineData("#GGGGGG")]
    public void RejectsColorsThatAreNotHex(string? raw)
    {
        Assert.Null(ColorHex.Normalize(raw));
    }

    [Theory]
    [InlineData("#3d7ec9", "#3d7ec9")]
    [InlineData("3d7ec9", "#3d7ec9")]
    [InlineData("#3D7EC9FF", "#3D7EC9")]
    [InlineData("  #aabbcc  ", "#aabbcc")]
    public void NormalizesHexColors(string raw, string expected)
    {
        Assert.Equal(expected, ColorHex.Normalize(raw));
    }

    [Fact]
    public void SummaryEmitsEveryKeyIncludingNullColor()
    {
        var summary = MetaResults.Summary("kingdom", 4, "Aletalda", 10, 1, null);

        Assert.Equal("kingdom", (string?)summary["type"]);
        Assert.Equal(4L, (long?)summary["id"]);
        Assert.Equal("Aletalda", (string?)summary["name"]);
        Assert.Equal(10, (int?)summary["population"]);
        Assert.Equal(1, (int?)summary["created_year"]);
        Assert.Equal(JTokenType.Null, summary["color_hex"]!.Type);
    }

    [Fact]
    public void DetailKeepsTheSummaryAndAnExplicitNullFact()
    {
        var summary = MetaResults.Summary("kingdom", 4, "Aletalda", 10, 1, "#3d7ec9");
        var extra = new ExtraBuilder().Id("king_id", null).Text("founder_name", "  ").Build();
        var detail = MetaResults.Detail(summary, new[] { "shiny" }, extra);

        Assert.Equal("kingdom", (string?)detail["type"]);
        Assert.Equal("#3d7ec9", (string?)detail["color_hex"]);
        Assert.Equal(new[] { "shiny" }, detail["traits"]!.Values<string>());
        Assert.Equal(JTokenType.Null, detail["extra"]!["king_id"]!.Type);
        Assert.Equal(JTokenType.Null, detail["extra"]!["founder_name"]!.Type);
    }

    [Fact]
    public void FamilyResultEmitsANullKingdom()
    {
        var member = new FamilyMember(3, "Mira", true, false, null, null, null);
        var result = MetaResults.Family(new[] { member }, new[] { new FamilyEdge(1, 3) });
        var node = (JObject)result["nodes"]![0]!;

        Assert.Equal(3L, (long?)node["actor_id"]);
        Assert.Equal("Mira", (string?)node["name"]);
        Assert.True((bool?)node["alive"]);
        Assert.False((bool?)node["is_king"]);
        Assert.Equal(JTokenType.Null, node["kingdom_id"]!.Type);
        Assert.Equal(1L, (long?)result["edges"]![0]!["parent_id"]);
        Assert.Equal(3L, (long?)result["edges"]![0]!["child_id"]);
    }

    [Fact]
    public void ExtraRefusesMoreThanFifteenKeys()
    {
        var builder = new ExtraBuilder();
        for (var i = 0; i < 16; i++)
            builder.Id("k" + i, i);

        var error = Assert.Throws<System.InvalidOperationException>(() => builder.Build());
        Assert.Contains("15", error.Message);
    }
}
