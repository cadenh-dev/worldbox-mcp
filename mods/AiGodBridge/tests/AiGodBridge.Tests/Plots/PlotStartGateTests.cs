using AiGodBridge.Core.Plots;
using Xunit;

namespace AiGodBridge.Tests.Plots;

public sealed class PlotStartGateTests
{
    private static PlotGateFacts Facts(
        bool authorIsDead = false,
        bool authorHasPlot = false,
        bool roleAllowed = true,
        bool canBeForced = true,
        bool worldLawsAllow = true) =>
        new(authorId: 7, authorIsDead, authorHasPlot, roleAllowed, canBeForced, worldLawsAllow);

    [Fact]
    public void EveryGatePassingAcceptsTheStart()
    {
        Assert.Null(PlotStartGate.Reject(Facts()));
    }

    [Theory]
    [InlineData(true, false, false, false, false, "actor 7 is dead")]
    [InlineData(false, true, false, false, false, "actor 7 already has a plot")]
    [InlineData(false, false, false, false, false, "author role cannot start this plot")]
    [InlineData(false, false, true, false, false, "the plot force conditions are not met")]
    [InlineData(false, false, true, true, false, "a world law this plot needs is off")]
    [InlineData(false, false, true, true, true, null)]
    public void TheFirstFailedGateNamesTheRefusal(
        bool authorIsDead,
        bool authorHasPlot,
        bool roleAllowed,
        bool canBeForced,
        bool worldLawsAllow,
        string? expected)
    {
        Assert.Equal(expected, PlotStartGate.Reject(
            Facts(authorIsDead, authorHasPlot, roleAllowed, canBeForced, worldLawsAllow)));
    }

    [Fact]
    public void ADebouncedAuthorIsBlamedBeforeAnUnknownRole()
    {
        // A dead author usually also fails the role probe; the message must say
        // "dead", because that is the fact the caller can act on.
        Assert.Equal("actor 7 is dead",
            PlotStartGate.Reject(Facts(authorIsDead: true, roleAllowed: false)));
    }

    [Fact]
    public void AnAuthorWithAPlotIsNotCancelledImplicitly()
    {
        // CONTRACTS.md 2.6: an author that already leads a plot is refused, and
        // the plot is left alone. The message says so without a "cancelled" verb.
        var reason = PlotStartGate.Reject(Facts(authorHasPlot: true));
        Assert.Equal("actor 7 already has a plot", reason);
        Assert.DoesNotContain("cancel", reason);
    }

    [Theory]
    [InlineData("new_war", "no kingdom to declare war on")]
    [InlineData("alliance_create", "no kingdom to ally with")]
    [InlineData("alliance_join", "no alliance to join")]
    [InlineData("alliance_destroy", "author's kingdom has no alliance")]
    [InlineData("attacker_stop_war", "no war the author's kingdom can stop")]
    [InlineData("cause_rebellion", "author's kingdom has no enemy city that is not a capital")]
    public void NoTargetReasonNamesWhatEachTypeNeeds(string typeId, string expected)
    {
        Assert.Equal(expected, PlotStartGate.NoTargetReason(typeId));
    }

    [Theory]
    [InlineData("summon_meteor_rain")]
    [InlineData("summon_hellstorm")]
    [InlineData("summon_demons")]
    [InlineData("big_cast_slowness")]
    public void RitesThatTargetAnEnemyCityShareOneReason(string typeId)
    {
        Assert.Equal("author's kingdom has no enemy city", PlotStartGate.NoTargetReason(typeId));
    }

    [Theory]
    [InlineData("rebellion")]
    [InlineData("new_book")]
    [InlineData("new_language")]
    [InlineData("big_cast_coffee")]
    [InlineData("totally_unknown")]
    [InlineData(null)]
    public void TypesWithNoTargetSearchHaveNoSpecificReason(string? typeId)
    {
        Assert.Null(PlotStartGate.NoTargetReason(typeId));
    }
}
