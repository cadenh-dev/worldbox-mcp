using AiGodBridge.Core.Plots;
using Xunit;

namespace AiGodBridge.Tests.Plots;

public sealed class PlotStateNamesTests
{
    // PlotState: Active = 0, Finished = 1, Cancelled = 2.
    [Theory]
    [InlineData(0, "active")]
    [InlineData(1, "finished")]
    [InlineData(2, "cancelled")]
    public void MapsTheThreeGameStates(int ordinal, string expected)
    {
        Assert.Equal(expected, PlotStateNames.FromOrdinal(ordinal));
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(3)]
    [InlineData(int.MaxValue)]
    public void ReportsAnUnknownOrdinalAsUnknown(int ordinal)
    {
        Assert.Equal(PlotStateNames.Unknown, PlotStateNames.FromOrdinal(ordinal));
    }

    [Fact]
    public void EveryContractStateIsLowercase()
    {
        Assert.Equal("active", PlotStateNames.Active);
        Assert.Equal("finished", PlotStateNames.Finished);
        Assert.Equal("cancelled", PlotStateNames.Cancelled);
    }
}
