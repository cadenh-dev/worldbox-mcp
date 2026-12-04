using System;
using System.Linq;
using AiGodBridge.Core.Actors;
using AiGodBridge.Core.Equipment;
using FluentAssertions;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Equipment;

public sealed class EquipmentResultTests
{
    [Fact]
    public void ToJsonEmitsTheContractShape()
    {
        var json = EquipmentResult.ToJson(new[] { Slot("weapon", "sword_iron", "Iron Sword") });

        json.Properties().Should().ContainSingle().Which.Name.Should().Be("equipment");
        var row = (JObject)json["equipment"]!.Should().ContainSingle().Subject;
        row.Properties().Select(property => property.Name).Should().Equal("slot", "item_id", "name");
        row["slot"]!.Value<string>().Should().Be("weapon");
        row["item_id"]!.Value<string>().Should().Be("sword_iron");
        row["name"]!.Value<string>().Should().Be("Iron Sword");
    }

    [Fact]
    public void AnActorWithNothingWornHasAnEmptyArray()
    {
        var json = EquipmentResult.ToJson(Array.Empty<EquipmentEntry>());

        json["equipment"].Should().BeOfType<JArray>().Which.Should().BeEmpty();
    }

    [Fact]
    public void RowsKeepTheOrderOfTheActorEquipment()
    {
        var json = EquipmentResult.ToJson(new[]
        {
            Slot("helmet", "helmet_iron", "Iron Helmet"),
            Slot("armor", "armor_iron", "Iron Armour"),
            Slot("weapon", "sword_iron", "Iron Sword"),
        });

        var slots = json["equipment"]!.Select(row => row["slot"]!.Value<string>());
        slots.Should().Equal("helmet", "armor", "weapon");
    }

    private static EquipmentEntry Slot(string slot, string itemId, string name) =>
        new(slot, itemId, name);
}
