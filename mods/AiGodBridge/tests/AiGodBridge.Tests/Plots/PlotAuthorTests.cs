using AiGodBridge.Core.Plots;
using Xunit;

namespace AiGodBridge.Tests.Plots;

public sealed class PlotAuthorTests
{
    [Fact]
    public void ARealIdIsKept()
    {
        Assert.Equal(42L, PlotAuthor.FromFounderId(42L));
    }

    [Theory]
    [InlineData(null)]
    [InlineData(-1L)]
    [InlineData(0L)]
    [InlineData(long.MinValue)]
    public void APlaceholderIdBecomesNull(long? founderId)
    {
        // `PlotData.founder_id` defaults to -1 and a save may hold any non-id.
        Assert.Null(PlotAuthor.FromFounderId(founderId));
    }

    [Fact]
    public void TheLargestIdIsKept()
    {
        Assert.Equal(long.MaxValue, PlotAuthor.FromFounderId(long.MaxValue));
    }
}
