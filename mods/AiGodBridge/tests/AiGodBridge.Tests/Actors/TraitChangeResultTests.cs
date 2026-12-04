using System.Linq;
using AiGodBridge.Core.Actors;
using FluentAssertions;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Actors;

public sealed class TraitChangeResultTests
{
    [Fact]
    public void AddedAndRemovedAreTheRealDifference()
    {
        var result = TraitChangeResult.Build(
            before: new[] { "strong", "quick" },
            after: new[] { "strong", "wise" },
            refusedAdds: new string[0]);

        result.Traits.Should().Equal("strong", "wise");
        result.Added.Should().Equal("wise");
        result.Removed.Should().Equal("quick");
        result.Rejected.Should().BeEmpty();
    }

    [Fact]
    public void AStrippedOppositeShowsUpAsRemovedEvenThoughNobodyAskedForIt()
    {
        var result = TraitChangeResult.Build(
            before: new[] { "coward" },
            after: new[] { "brave" },
            refusedAdds: new string[0]);

        result.Added.Should().Equal("brave");
        result.Removed.Should().Equal("coward");
    }

    [Fact]
    public void RefusedAddsAreReportedWithTheGameRefusedReason()
    {
        var result = TraitChangeResult.Build(
            before: new[] { "strong" },
            after: new[] { "strong" },
            refusedAdds: new[] { "strong" });

        result.Added.Should().BeEmpty();
        result.Rejected.Should().ContainSingle();
        result.Rejected[0].Id.Should().Be("strong");
        result.Rejected[0].Reason.Should().Be("game refused");
    }

    [Fact]
    public void DuplicateRefusalsAreReportedOnce()
    {
        var result = TraitChangeResult.Build(
            before: new[] { "strong" },
            after: new[] { "strong" },
            refusedAdds: new[] { "strong", "strong" });

        result.Rejected.Should().ContainSingle();
    }

    [Fact]
    public void ToJsonCarriesEveryContractKey()
    {
        var result = TraitChangeResult.Build(
            before: new[] { "quick" },
            after: new[] { "wise" },
            refusedAdds: new[] { "wise" });

        var json = result.ToJson();

        json.Properties().Select(property => property.Name).Should()
            .Equal("traits", "added", "removed", "rejected");
        ((JArray)json["rejected"]!).Should().ContainSingle();
        var rejection = (JObject)((JArray)json["rejected"]!)[0]!;
        rejection.Properties().Select(property => property.Name).Should().Equal("id", "reason");
    }

    [Fact]
    public void ListsAreSortedOrdinal()
    {
        var result = TraitChangeResult.Build(
            before: new[] { "zeta", "beta" },
            after: new[] { "alpha", "beta" },
            refusedAdds: new[] { "omega" });

        result.Traits.Should().Equal("alpha", "beta");
        result.Removed.Should().Equal("zeta");
        result.Added.Should().Equal("alpha");
        result.Rejected.Should().ContainSingle().Which.Id.Should().Be("omega");
    }
}

public sealed class ActorNameTests
{
    [Theory]
    [InlineData("Ann", "Ann")]
    [InlineData("  Ann  ", "Ann")]
    [InlineData("A", "A")]
    public void TrimsAndKeepsValidNames(string input, string expected)
    {
        ActorName.Normalize(input).Should().Be(expected);
    }

    [Fact]
    public void FortyCharactersIsTheLongestName()
    {
        var forty = new string('a', 40);
        ActorName.Normalize(forty).Should().Be(forty);
        ActorName.Normalize(new string('a', 41)).Should().BeNull();
    }

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData(" ")]
    [InlineData("Ann\n")]
    [InlineData("An\0n")]
    [InlineData("\tAnn")]
    public void InvalidNamesAreRejected(string input)
    {
        ActorName.Normalize(input).Should().BeNull();
    }

    [Fact]
    public void NullIsRejected()
    {
        ActorName.Normalize(null).Should().BeNull();
    }

    [Fact]
    public void PaddingDoesNotCountTowardsTheLimit()
    {
        var name = new string('a', 40);

        ActorName.Normalize($"  {name}  ").Should().Be(name);
    }

    [Fact]
    public void CountsCodePointsNotUtf16Units()
    {
        // An emoji is two UTF-16 units but one character, the way JSON Schema counts.
        ActorName.CountCharacters("😀😀").Should().Be(2);
        ActorName.CountCharacters("ab").Should().Be(2);
    }
}
