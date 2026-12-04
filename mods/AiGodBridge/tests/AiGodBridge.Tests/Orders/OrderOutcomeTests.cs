using System.Linq;
using AiGodBridge.Core.Orders;
using FluentAssertions;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Orders;

public sealed class OrderOutcomeTests
{
    [Fact]
    public void AnAcceptedOrderEmitsBothKeysWithANullReason()
    {
        // CONTRACTS.md section 1: every result key, with an explicit null for no value.
        var json = OrderOutcome.Accept().ToJson();

        json.Properties().Select(property => property.Name)
            .Should().BeEquivalentTo(new[] { "accepted", "reason" });
        json["accepted"]!.Type.Should().Be(JTokenType.Boolean);
        json["accepted"]!.Value<bool>().Should().BeTrue();
        json["reason"]!.Type.Should().Be(JTokenType.Null);
    }

    [Fact]
    public void ARefusedOrderCarriesItsReason()
    {
        var json = OrderOutcome.Refuse("the tile is not reachable").ToJson();

        json["accepted"]!.Value<bool>().Should().BeFalse();
        json["reason"]!.Value<string>().Should().Be("the tile is not reachable");
    }

    [Fact]
    public void TrueIsTheOnlySuccessValue()
    {
        var accepted = OrderOutcome.ForMove(MoveAnswer.Accepted);

        accepted.Accepted.Should().BeTrue();
        accepted.Reason.Should().BeNull();
    }

    [Theory]
    [InlineData(MoveAnswer.Refused, OrderOutcome.NoPath)]
    [InlineData(MoveAnswer.NotStarted, OrderOutcome.NoPathStarted)]
    public void ARefusedOrUnstartedMoveIsNotAcceptedAndSaysWhy(MoveAnswer answer, string reason)
    {
        var outcome = OrderOutcome.ForMove(answer);

        outcome.Accepted.Should().BeFalse();
        outcome.Reason.Should().Be(reason);
    }
}
