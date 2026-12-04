using System;
using System.Linq;
using AiGodBridge.Core.Laws;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Laws;

public sealed class AssetSuggestionsTests
{
    private static readonly string[] Known =
    {
        "world_law_diplomacy",
        "world_law_rebellions",
        "world_law_old_age",
        "world_law_hunger",
    };

    [Fact]
    public void ATypoGetsTheClosestIds()
    {
        var hints = AssetSuggestions.For("world_law_rebelions", Known);

        hints.Should().StartWith(new[] { "world_law_rebellions" });
        hints.Should().HaveCountLessThanOrEqualTo(5);
    }

    [Fact]
    public void FiveSuggestionsAtMost()
    {
        var many = Enumerable.Range(0, 20).Select(index => $"world_law_{index:D2}").ToArray();

        AssetSuggestions.For("world_law_05", many).Should().HaveCount(5);
        AssetSuggestions.For("world_law_05", many, 2).Should().HaveCount(2);
    }

    [Fact]
    public void NoInputOrNoCandidatesGivesNoHints()
    {
        AssetSuggestions.For(null, Known).Should().BeEmpty();
        AssetSuggestions.For("", Known).Should().BeEmpty();
        AssetSuggestions.For("age_chaos", Array.Empty<string>()).Should().BeEmpty();
    }
}
