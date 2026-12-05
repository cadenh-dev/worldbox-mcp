using AiGodBridge.Core;
using AiGodBridge.Core.Actors;
using AiGodBridge.Core.Equipment;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Equipment;

public sealed class SlotNamesTests
{
    [Fact]
    public void EveryReportedSlotIsAccepted()
    {
        foreach (var slot in EquipmentSlots.All)
            SlotNames.Require(slot, EquipmentSlots.All).Should().Be(slot);
    }

    [Fact]
    public void AnUnknownSlotIsAnArgErrorThatListsEverySlot()
    {
        var error = FluentActions.Invoking(() => SlotNames.Require("hat", EquipmentSlots.All))
            .Should().Throw<ArgError>().Which;

        error.Field.Should().Be("slot");
        error.Message.Should().Be(
            "slot: must be one of: weapon, helmet, armor, boots, ring, amulet");
    }

    [Fact]
    public void AMissingOrEmptySlotIsRejectedTheSameWay()
    {
        foreach (var requested in new[] { null, "" })
        {
            var error = FluentActions.Invoking(() => SlotNames.Require(requested, EquipmentSlots.All))
                .Should().Throw<ArgError>().Which;
            error.Field.Should().Be("slot");
            error.Message.Should().Contain("must be one of");
        }
    }

    [Fact]
    public void SlotNamesAreCaseSensitive()
    {
        var error = FluentActions.Invoking(() => SlotNames.Require("Weapon", EquipmentSlots.All))
            .Should().Throw<ArgError>().Which;

        error.Message.Should().Contain("weapon");
    }

    [Fact]
    public void TheErrorListsTheNamesTheCallerReports()
    {
        var error = FluentActions.Invoking(() => SlotNames.Require("hat", new[] { "weapon", "ring" }))
            .Should().Throw<ArgError>().Which;

        error.Message.Should().Be("slot: must be one of: weapon, ring");
    }
}
