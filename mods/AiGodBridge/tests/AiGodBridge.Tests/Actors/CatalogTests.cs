using AiGodBridge.Core.Actors;
using AiGodBridge.Core;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Actors;

public sealed class TraitKindsTests
{
    [Fact]
    public void EveryKindIsAKnownKind()
    {
        TraitKinds.All.Should().HaveCount(7);
        TraitKinds.All.Should().OnlyHaveUniqueItems();
        TraitKinds.All.Should().Contain("actor").And.Contain("subspecies");
    }

    [Fact]
    public void DisplayNamePrefersTheLocalizedTextAndFallsBackToTheId()
    {
        TraitKinds.DisplayName("strong", "trait_strong", _ => "Strong").Should().Be("Strong");
        TraitKinds.DisplayName("strong", "trait_strong", _ => null).Should().Be("strong");
        TraitKinds.DisplayName("strong", null, _ => "ignored").Should().Be("strong");
    }

    [Fact]
    public void GroupFallsBackToTheKindName()
    {
        TraitKinds.Group("actor", "physique").Should().Be("physique");
        TraitKinds.Group("actor", null).Should().Be("actor");
        TraitKinds.Group("actor", "").Should().Be("actor");
    }
}

public sealed class UnknownAssetTests
{
    [Fact]
    public void MessageNamesTheKindAndTheId()
    {
        var unknown = UnknownAsset.For("trait", "stronk", new[] { "strong", "quick" });

        unknown.Message.Should().Be("unknown trait 'stronk'");
    }

    [Fact]
    public void SuggestionsAreTheClosestIdsCappedAtFive()
    {
        var unknown = UnknownAsset.For(
            "trait",
            "strong",
            new[] { "strong", "quick", "smart", "wise", "tough", "nimble" });

        unknown.Suggestions.Should().HaveCountLessOrEqualTo(UnknownAsset.MaxSuggestions);
        unknown.Suggestions[0].Should().Be("strong");
    }

    [Fact]
    public void FirstMissingReturnsNullWhenEveryIdIsKnown()
    {
        UnknownAsset.FirstMissing("trait", new[] { "strong", "quick" }, new[] { "strong", "quick", "wise" })
            .Should().BeNull();
    }

    [Fact]
    public void FirstMissingReportsTheFirstUnknownId()
    {
        var unknown = UnknownAsset.FirstMissing(
            "trait",
            new[] { "strong", "stronk", "quik" },
            new[] { "strong", "quick", "smart" });

        unknown.Should().NotBeNull();
        unknown!.Message.Should().Be("unknown trait 'stronk'");
        unknown.Suggestions.Should().Contain("strong");
    }

    [Fact]
    public void FirstMissingIgnoresAnEmptyRequest()
    {
        UnknownAsset.FirstMissing("trait", System.Array.Empty<string>(), new[] { "strong" })
            .Should().BeNull();
    }
}

public sealed class EquipmentSlotsTests
{
    [Fact]
    public void ListsEveryGameSlotLowercase()
    {
        EquipmentSlots.All.Should().Equal(
            "weapon", "helmet", "armor", "boots", "ring", "amulet");
    }

    [Fact]
    public void ConvertsAnEnumsNameToTheContractName()
    {
        EquipmentSlots.FromEnumName("Weapon").Should().Be("weapon");
        EquipmentSlots.FromEnumName("Helmet").Should().Be("helmet");
        EquipmentSlots.FromEnumName(null).Should().Be("unknown");
    }

    [Fact]
    public void KnowsOnlyTheSixDeclaredSlots()
    {
        EquipmentSlots.IsKnown("weapon").Should().BeTrue();
        EquipmentSlots.IsKnown("Weapon").Should().BeFalse();
        EquipmentSlots.IsKnown(null).Should().BeFalse();
    }
}
