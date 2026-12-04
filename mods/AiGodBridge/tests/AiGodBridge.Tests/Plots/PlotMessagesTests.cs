using AiGodBridge.Core.Plots;
using Xunit;

namespace AiGodBridge.Tests.Plots;

public sealed class PlotMessagesTests
{
    [Fact]
    public void CouldNotStartUsesTheContractMessageWithoutAReason()
    {
        Assert.Equal("plot could not start", PlotMessages.CouldNotStart(null));
        Assert.Equal("plot could not start", PlotMessages.CouldNotStart(""));
    }

    [Fact]
    public void CouldNotStartAppendsTheReason()
    {
        Assert.Equal(
            "plot could not start: the plot conditions are not met",
            PlotMessages.CouldNotStart("the plot conditions are not met"));
    }

    [Fact]
    public void UnknownTypeNamesTheId()
    {
        Assert.Equal("unknown plot type 'summon_meteor_rain'", PlotMessages.UnknownType("summon_meteor_rain"));
    }

    [Fact]
    public void NotActiveNamesTheState()
    {
        Assert.Equal("plot 7 is not active (state finished)", PlotMessages.NotActive(7, "finished"));
    }
}
