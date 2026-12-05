using AiGodBridge.Core.Chronicle;
using Xunit;

namespace AiGodBridge.Tests.Chronicle;

public sealed class AgeChangedEventTests
{
    [Theory]
    [InlineData("age_hope")]
    [InlineData(null)]
    public void EncodesTheCurrentAndOptionalPreviousAge(string? previousId)
    {
        var entry = Assert.IsType<RawEventData>(
            AgeChangedEvent.Create("age_dark", previousId, 605.5, 11));

        Assert.Equal("aigod_age_changed", entry.AssetId);
        Assert.Equal("age_dark", entry.Special1);
        Assert.Equal(previousId, entry.Special2);
        Assert.Equal(605.5, entry.GameTime);
        Assert.Equal(11, entry.Year);
    }

    [Theory]
    [InlineData("age_hope")]
    [InlineData(null)]
    [InlineData("")]
    public void IgnoresUnchangedOrMissingCurrentAges(string? currentId)
    {
        Assert.Null(AgeChangedEvent.Create(currentId, "age_hope", 605.5, 11));
    }
}
