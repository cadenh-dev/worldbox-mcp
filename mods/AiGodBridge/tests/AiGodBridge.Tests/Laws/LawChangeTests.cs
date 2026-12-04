using AiGodBridge.Core.Laws;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Laws;

public sealed class LawChangeTests
{
    [Theory]
    [InlineData(false, true, true)]
    [InlineData(true, false, true)]
    [InlineData(true, true, true)]
    [InlineData(false, false, true)]
    public void AStorableLawTakesTheRequestedValue(bool current, bool requested, bool canTurnOff)
    {
        var plan = LawChange.Plan(current, requested, canTurnOff);

        plan.Value.Should().Be(requested);
        plan.Changed.Should().Be(current != requested);
        plan.RunEnabledHook.Should().Be(!current && requested);
    }

    [Fact]
    public void ALawThatCannotTurnOffOnlyTurnsOn()
    {
        var turnOn = LawChange.Plan(current: false, requested: true, canTurnOff: false);

        turnOn.Value.Should().BeTrue();
        turnOn.Changed.Should().BeTrue();
        turnOn.RunEnabledHook.Should().BeTrue();
    }

    [Fact]
    public void ALawThatCannotTurnOffIgnoresAnOffRequest()
    {
        var turnOff = LawChange.Plan(current: true, requested: false, canTurnOff: false);

        turnOff.Value.Should().BeTrue("the game refuses to turn this law off");
        turnOff.Changed.Should().BeFalse("nothing changed, so no side effects run");
        turnOff.RunEnabledHook.Should().BeFalse();
    }

    [Fact]
    public void AnAlreadyOffLawThatCannotTurnOffStaysOff()
    {
        var plan = LawChange.Plan(current: false, requested: false, canTurnOff: false);

        plan.Value.Should().BeFalse();
        plan.Changed.Should().BeFalse();
        plan.RunEnabledHook.Should().BeFalse();
    }

    [Fact]
    public void SettingTheSameValueChangesNothing()
    {
        var plan = LawChange.Plan(current: true, requested: true, canTurnOff: true);

        plan.Changed.Should().BeFalse();
        plan.RunEnabledHook.Should().BeFalse();
    }
}
