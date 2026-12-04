using System.Linq;
using AiGodBridge.Core.Actors;
using FluentAssertions;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Actors;

public sealed class ActorDetailTests
{
    [Fact]
    public void ToJsonEmitsEveryContractKey()
    {
        var json = new ActorDetail { Id = 7, Name = "Ann", SpeciesId = "human" }.ToJson();

        json.Properties().Select(property => property.Name).Should().Equal(
            "id", "name", "species_id", "alive", "x", "y", "age", "level", "health",
            "max_health", "kills", "kingdom_id", "city_id", "clan_id", "family_id",
            "culture_id", "religion_id", "language_id", "parent_ids", "is_king",
            "is_city_leader", "is_favorite", "traits", "equipment");
    }

    [Fact]
    public void MissingLinksAreExplicitNullsNotAbsentKeys()
    {
        var json = new ActorDetail().ToJson();

        foreach (var key in new[]
                 {
                     "kingdom_id", "city_id", "clan_id", "family_id", "culture_id",
                     "religion_id", "language_id",
                 })
        {
            json.ContainsKey(key).Should().BeTrue($"{key} must be present");
            json[key]!.Type.Should().Be(JTokenType.Null);
        }
    }

    [Fact]
    public void LinksAreIntegersWhenPresent()
    {
        var detail = new ActorDetail { KingdomId = 3, CityId = 9 };
        var json = detail.ToJson();

        json["kingdom_id"]!.Value<long>().Should().Be(3);
        json["city_id"]!.Value<long>().Should().Be(9);
        json["clan_id"]!.Type.Should().Be(JTokenType.Null);
    }

    [Fact]
    public void ListsAreArraysAlsoWhenEmpty()
    {
        var json = new ActorDetail().ToJson();

        json["parent_ids"].Should().BeOfType<JArray>().Which.Should().BeEmpty();
        json["traits"].Should().BeOfType<JArray>().Which.Should().BeEmpty();
        json["equipment"].Should().BeOfType<JArray>().Which.Should().BeEmpty();
    }

    [Fact]
    public void EquipmentEntriesCarrySlotItemIdAndName()
    {
        var detail = new ActorDetail();
        detail.Equipment.Add(new EquipmentEntry("weapon", "sword_iron", "Iron Sword"));

        var entry = (JObject)detail.ToJson()["equipment"]![0]!;

        entry.Properties().Select(property => property.Name).Should().Equal("slot", "item_id", "name");
        entry["slot"]!.Value<string>().Should().Be("weapon");
        entry["item_id"]!.Value<string>().Should().Be("sword_iron");
        entry["name"]!.Value<string>().Should().Be("Iron Sword");
    }
}
