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
        plan.Refused.Should().BeFalse();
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
    public void ARequestToTurnOffALawThatCanNeverTurnOffIsRefused()
    {
        // The cursed world law: the window's click would do nothing, so the command says so
        // instead of reporting a success the caller cannot rely on.
        var turnOff = LawChange.Plan(current: true, requested: false, canTurnOff: false);

        turnOff.Refused.Should().BeTrue();
        turnOff.Refusal.Should().Be(LawRefusal.CannotTurnOff);
        turnOff.Changed.Should().BeFalse("nothing may change");
        turnOff.RunEnabledHook.Should().BeFalse();
    }

    [Fact]
    public void APremiumLawWithoutPremiumIsRefused()
    {
        var plan = LawChange.Plan(current: false, requested: true, canTurnOff: true,
            requiresPremium: true, premiumActive: false);

        plan.Refused.Should().BeTrue();
        plan.Refusal.Should().Be(LawRefusal.Premium);
        plan.Changed.Should().BeFalse();
        plan.RunEnabledHook.Should().BeFalse();
    }

    [Fact]
    public void APremiumLawWithPremiumBehavesLikeAnyOtherLaw()
    {
        var plan = LawChange.Plan(current: false, requested: true, canTurnOff: true,
            requiresPremium: true, premiumActive: true);

        plan.Refused.Should().BeFalse();
        plan.Value.Should().BeTrue();
        plan.Changed.Should().BeTrue();
        plan.RunEnabledHook.Should().BeTrue();
    }

    [Fact]
    public void SettingTheSameValueChangesNothing()
    {
        var plan = LawChange.Plan(current: true, requested: true, canTurnOff: true);

        plan.Changed.Should().BeFalse();
        plan.RunEnabledHook.Should().BeFalse();
    }
}
