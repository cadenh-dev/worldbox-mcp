using System;
using System.Linq;
using AiGodBridge.Core.Kingdoms;
using FluentAssertions;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Kingdoms;

public sealed class SummaryProjectionTests
{
    private static JObject Detail() => JObject.Parse(
        "{\"type\":\"kingdom\",\"id\":12,\"name\":\"Aletalda\",\"population\":34,"
        + "\"created_year\":3,\"color_hex\":null,\"traits\":[\"strong\"],\"extra\":{\"king_id\":7}}");

    [Fact]
    public void KeepsTheSummaryKeysInContractOrder()
    {
        var summary = SummaryProjection.Project(Detail());

        summary.Properties().Select(property => property.Name)
            .Should().Equal("type", "id", "name", "population", "created_year", "color_hex");
        summary["name"]!.Value<string>().Should().Be("Aletalda");
        summary["id"]!.Value<long>().Should().Be(12);
    }

    [Fact]
    public void DropsTraitsAndExtra()
    {
        var summary = SummaryProjection.Project(Detail());

        summary.ContainsKey("traits").Should().BeFalse();
        summary.ContainsKey("extra").Should().BeFalse();
    }

    [Fact]
    public void KeepsAnExplicitNullColor()
    {
        var summary = SummaryProjection.Project(Detail());

        summary.TryGetValue("color_hex", out var color).Should().BeTrue();
        color!.Type.Should().Be(JTokenType.Null);
    }

    [Fact]
    public void CopiesRatherThanAliasesTheDetail()
    {
        var detail = Detail();
        var summary = SummaryProjection.Project(detail);
        summary["name"] = "Eldergrove";

        detail["name"]!.Value<string>().Should().Be("Aletalda");
    }

    [Fact]
    public void FailsOnADetailWithoutAKey()
    {
        var detail = JObject.Parse("{\"type\":\"city\",\"id\":0}");

        Assert.Throws<InvalidOperationException>(() => SummaryProjection.Project(detail));
    }

    [Fact]
    public void FailsOnANullDetail()
    {
        Assert.Throws<ArgumentNullException>(() => SummaryProjection.Project(null!));
    }
}
