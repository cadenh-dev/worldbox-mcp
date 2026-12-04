using AiGodBridge.Core.Laws;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Laws;

public sealed class AgeScheduleTests
{
    [Theory]
    [InlineData("next", AgeWhen.Next)]
    [InlineData("now", AgeWhen.Now)]
    public void TheContractNamesMapToTheTwoModes(string name, AgeWhen expected)
    {
        // The wheel slot comes from the game's `getNextSlotIndex`, so the only pure logic
        // left here is the name mapping.
        AgeSchedule.ParseWhen(name).Should().Be(expected);
    }

    [Fact]
    public void TheSchemaListsBothModes()
    {
        AgeSchedule.WhenNames.Should().Equal("next", "now");
    }

    [Fact]
    public void TheModeNamesAreTheContractStrings()
    {
        AgeSchedule.WhenNext.Should().Be("next");
        AgeSchedule.WhenNow.Should().Be("now");
    }
}
