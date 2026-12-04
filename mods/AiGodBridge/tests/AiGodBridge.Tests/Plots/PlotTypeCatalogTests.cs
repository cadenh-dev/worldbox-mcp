using System.Collections.Generic;
using AiGodBridge.Core.Plots;
using Xunit;

namespace AiGodBridge.Tests.Plots;

public sealed class PlotTypeCatalogTests
{
    [Fact]
    public void GroupOfKeepsTheAssetGroup()
    {
        Assert.Equal("rites_wrathful", PlotTypeCatalog.GroupOf("rites_wrathful"));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    public void GroupOfFallsBackForAMissingGroup(string? group)
    {
        // PlotSummaryTypeInfo.group has min_length 1, so an empty string is no value.
        Assert.Equal("unknown", PlotTypeCatalog.GroupOf(group));
    }

    [Fact]
    public void TypeIdPrefersTheLoadedAsset()
    {
        Assert.Equal("rebellion", PlotTypeCatalog.TypeIdOf("rebellion", "old_id"));
    }

    [Fact]
    public void TypeIdFallsBackToTheSavedData()
    {
        // A save can name a plot type this build no longer loads.
        Assert.Equal("old_id", PlotTypeCatalog.TypeIdOf(null, "old_id"));
    }

    [Theory]
    [InlineData(null, null)]
    [InlineData("", "")]
    [InlineData(null, "")]
    public void TypeIdIsNeverEmpty(string? assetId, string? dataId)
    {
        Assert.Equal("unknown", PlotTypeCatalog.TypeIdOf(assetId, dataId));
    }

    [Fact]
    public void UnknownTypeSuggestionsAreClosestFirst()
    {
        var known = new List<string> { "summon_meteor_rain", "summon_earthquake", "rebellion" };
        var suggestions = PlotTypeCatalog.UnknownTypeSuggestions("summon_meteor_rain", known);
        Assert.Equal("summon_meteor_rain", suggestions[0]);
    }

    [Fact]
    public void UnknownTypeSuggestionsCapAtFive()
    {
        var known = new List<string>();
        for (var i = 0; i < 20; i++)
            known.Add($"plot_{i}");

        Assert.Equal(5, PlotTypeCatalog.UnknownTypeSuggestions("plot", known).Count);
    }

    [Fact]
    public void SortedIdsIsOrdinalAscending()
    {
        var sorted = PlotTypeCatalog.SortedIds(new[] { "rebellion", "new_war", "alliance_create" });
        Assert.Equal(new[] { "alliance_create", "new_war", "rebellion" }, sorted);
    }
}
