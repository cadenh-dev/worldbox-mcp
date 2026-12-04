using AiGodBridge.Core.Kingdoms;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Kingdoms;

public sealed class MetaNameTests
{
    [Theory]
    [InlineData("Aletalda")]
    [InlineData("  Eldergrove  ")]
    [InlineData("A")]
    [InlineData("Iron Deep")]
    public void AcceptsUsableNames(string value)
    {
        var name = MetaName.Normalize(value);
        name.Should().NotBeNull();
        name.Should().Be(value.Trim());
    }

    [Fact]
    public void AcceptsFortyCharacters()
    {
        var name = new string('a', MetaName.MaxLength);
        MetaName.Normalize(name).Should().Be(name);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("tab\there")]
    [InlineData("line\nbreak")]
    public void RejectsAnEmptyOrControlName(string? value) =>
        MetaName.Normalize(value).Should().BeNull();

    [Fact]
    public void RejectsFortyOneCharacters() =>
        MetaName.Normalize(new string('a', MetaName.MaxLength + 1)).Should().BeNull();

    [Fact]
    public void SurroundingSpacesDoNotCountTowardsTheLimit() =>
        MetaName.Normalize("  " + new string('a', MetaName.MaxLength) + "  ").Should()
            .Be(new string('a', MetaName.MaxLength));

    [Theory]
    [InlineData("Aletalda", "Aletalda", false)]
    [InlineData("Aletalda", "Aletalda ", true)]
    [InlineData(" Aletalda ", "Aletalda", false)]
    [InlineData("Aletalda", "alet alda", true)]
    [InlineData(null, "Aletalda", true)]
    public void ComparesTrimmedNames(string? current, string requested, bool changes) =>
        MetaName.Changes(current, requested).Should().Be(changes);
}
