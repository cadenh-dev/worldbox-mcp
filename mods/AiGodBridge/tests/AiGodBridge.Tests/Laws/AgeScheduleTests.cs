using AiGodBridge.Core.Laws;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Laws;

public sealed class AgeScheduleTests
{
    [Theory]
    [InlineData(0, 8, 1)]
    [InlineData(3, 8, 4)]
    [InlineData(6, 8, 7)]
    [InlineData(7, 8, 0)]
    public void TheNextSlotFollowsTheCurrentOneAndWraps(int current, int count, int expected)
    {
        AgeSchedule.NextSlotIndex(current, count).Should().Be(expected);
    }

    [Fact]
    public void AnEmptyWheelHasNoNextSlot()
    {
        AgeSchedule.NextSlotIndex(5, 0).Should().Be(0);
    }

    [Fact]
    public void ANegativeIndexStillLandsOnTheWheel()
    {
        AgeSchedule.NextSlotIndex(-1, 8).Should().Be(0);
        AgeSchedule.NextSlotIndex(-2, 8).Should().Be(7);
    }

    [Fact]
    public void NextWritesTheSlotWithoutAdvancing()
    {
        var plan = AgeSchedule.Plan(AgeWhen.Next, currentSlot: 2, slotCount: 8);

        plan.SlotIndex.Should().Be(3);
        plan.StartNextAge.Should().BeFalse();
    }

    [Fact]
    public void NowWritesTheNextSlotAndAdvances()
    {
        var plan = AgeSchedule.Plan(AgeWhen.Now, currentSlot: 7, slotCount: 8);

        plan.SlotIndex.Should().Be(0);
        plan.StartNextAge.Should().BeTrue();
    }

    [Theory]
    [InlineData("next", AgeWhen.Next)]
    [InlineData("now", AgeWhen.Now)]
    public void TheContractNamesMapToTheTwoModes(string name, AgeWhen expected)
    {
        AgeSchedule.ParseWhen(name).Should().Be(expected);
    }

    [Fact]
    public void TheSchemaListsBothModes()
    {
        AgeSchedule.WhenNames.Should().Equal("next", "now");
    }
}
