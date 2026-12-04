using AiGodBridge.Core;
using AiGodBridge.Core.Orders;
using FluentAssertions;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Orders;

/// <summary>
/// Which arguments each action needs is decided here, not in the JSON schema: the contract
/// declares `x`, `y` and `target_actor_id` optional for `aigod_actor_order` as a whole.
/// </summary>
public sealed class OrderRequestTests
{
    // A named struct, not a tuple: tuples are banned in this repository.
    private readonly struct Field
    {
        public Field(string name, object? value)
        {
            Name = name;
            Value = value;
        }

        public string Name { get; }
        public object? Value { get; }
    }

    private static Field F(string name, object? value) => new(name, value);

    private static JObject Args(string action, params Field[] extra)
    {
        var args = new JObject { ["actor_id"] = 7, ["action"] = action };
        foreach (var field in extra)
            args[field.Name] = field.Value == null ? JValue.CreateNull() : new JValue(field.Value);
        return args;
    }

    private static string Message(JObject args) =>
        Assert.Throws<ArgError>(() => OrderRequest.From(args)).Message;

    [Fact]
    public void GoToKeepsTheTileAndNoTarget()
    {
        var request = OrderRequest.From(Args(OrderAction.GoTo, F("x", 12), F("y", 34)));

        request.ActorId.Should().Be(7);
        request.Action.Should().Be(OrderAction.GoTo);
        request.X.Should().Be(12);
        request.Y.Should().Be(34);
        request.TargetActorId.Should().BeNull();
    }

    [Fact]
    public void GoToWithoutXIsRefused()
    {
        Message(Args(OrderAction.GoTo, F("y", 34))).Should().Be("x: is required");
    }

    [Fact]
    public void GoToWithoutYIsRefused()
    {
        Message(Args(OrderAction.GoTo, F("x", 12))).Should().Be("y: is required");
    }

    [Fact]
    public void GoToRefusesTheAttackArgument()
    {
        Message(Args(OrderAction.GoTo, F("x", 12), F("y", 34), F("target_actor_id", 9)))
            .Should().Be("target_actor_id: does not apply to go_to");
    }

    [Fact]
    public void AnOffMapTileIsAcceptedOnPurpose()
    {
        // The map size is not an argument, so an off-map tile must reach the game side and
        // answer OUT_OF_BOUNDS there. A negative coordinate is not BAD_ARGS.
        var request = OrderRequest.From(Args(OrderAction.GoTo, F("x", -5), F("y", 100000)));

        request.X.Should().Be(-5);
        request.Y.Should().Be(100000);
    }

    [Fact]
    public void AttackKeepsTheTargetAndNoTile()
    {
        var request = OrderRequest.From(Args(OrderAction.Attack, F("target_actor_id", 9)));

        request.Action.Should().Be(OrderAction.Attack);
        request.TargetActorId.Should().Be(9);
        request.X.Should().BeNull();
        request.Y.Should().BeNull();
    }

    [Fact]
    public void AttackWithoutATargetIsRefused()
    {
        Message(Args(OrderAction.Attack)).Should().Be("target_actor_id: is required");
    }

    [Theory]
    [InlineData("x")]
    [InlineData("y")]
    public void AttackRefusesTheTileArguments(string name)
    {
        Message(Args(OrderAction.Attack, F("target_actor_id", 9), F(name, 12)))
            .Should().Be($"{name}: does not apply to attack");
    }

    [Fact]
    public void AnActorCannotAttackItself()
    {
        Message(Args(OrderAction.Attack, F("target_actor_id", 7)))
            .Should().Be("target_actor_id: an actor cannot attack itself");
    }

    [Fact]
    public void StopTakesNothing()
    {
        var request = OrderRequest.From(Args(OrderAction.Stop));

        request.ActorId.Should().Be(7);
        request.Action.Should().Be(OrderAction.Stop);
        request.X.Should().BeNull();
        request.Y.Should().BeNull();
        request.TargetActorId.Should().BeNull();
    }

    [Theory]
    [InlineData("x")]
    [InlineData("y")]
    [InlineData("target_actor_id")]
    public void StopRefusesEveryOtherArgument(string name)
    {
        Message(Args(OrderAction.Stop, F(name, 12))).Should().Be($"{name}: does not apply to stop");
    }

    [Fact]
    public void AnUnknownActionIsRefused()
    {
        Message(Args("charge")).Should().Be("action: must be one of: go_to, attack, stop");
    }

    [Fact]
    public void AMissingActionIsRefused()
    {
        Message(new JObject { ["actor_id"] = 7 }).Should().Be("action: is required");
    }

    [Fact]
    public void AMissingActorIsRefused()
    {
        Message(new JObject { ["action"] = OrderAction.Stop }).Should().Be("actor_id: is required");
    }

    [Fact]
    public void ANegativeActorIdIsRefused()
    {
        Message(new JObject { ["actor_id"] = -1, ["action"] = OrderAction.Stop })
            .Should().Be("actor_id: must be between 0 and 9223372036854775807");
    }

    [Fact]
    public void UnknownArgumentsAreRefused()
    {
        Message(Args(OrderAction.Stop, F("forget", true))).Should().Be("forget: unknown argument");
    }

    [Fact]
    public void AnIntegralFloatIsAnInteger()
    {
        // CONTRACTS.md section 1: integral floats are integers, so 5.0 is a tile.
        var request = OrderRequest.From(new JObject
        {
            ["actor_id"] = 7.0,
            ["action"] = OrderAction.GoTo,
            ["x"] = 5.0,
            ["y"] = 6.0,
        });

        request.ActorId.Should().Be(7);
        request.X.Should().Be(5);
        request.Y.Should().Be(6);
    }

    [Fact]
    public void ANonIntegralFloatIsRefused()
    {
        Message(Args(OrderAction.GoTo, F("x", 5.5), F("y", 6))).Should().Be("x: must be an integer");
    }

    [Fact]
    public void AStringTileIsRefused()
    {
        Message(Args(OrderAction.GoTo, F("x", "5"), F("y", 6))).Should().Be("x: must be an integer");
    }

    [Fact]
    public void ATileBeyondTheIntegerRangeIsRefused()
    {
        Message(Args(OrderAction.GoTo, F("x", 5000000000L), F("y", 6)))
            .Should().Be("x: must be between -2147483648 and 2147483647");
    }

    [Fact]
    public void NullArgumentsCountAsAbsent()
    {
        // CONTRACTS.md section 1: an optional field is omitted or null, and readers accept both.
        var request = OrderRequest.From(
            Args(OrderAction.Stop, F("x", null), F("y", null), F("target_actor_id", null)));

        request.Action.Should().Be(OrderAction.Stop);
        request.X.Should().BeNull();
    }
}
