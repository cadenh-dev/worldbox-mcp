using AiGodBridge.Core.Kingdoms;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Kingdoms;

public sealed class EditTargetTests
{
    [Theory]
    [InlineData(1, true, true, true)]
    [InlineData(4, true, true, true)]
    [InlineData(0, true, true, false)]
    [InlineData(-1, true, true, false)]
    [InlineData(1, false, true, false)]
    [InlineData(1, true, false, false)]
    public void KingdomEditableNeedsPositiveAliveCivilized(long id, bool alive, bool civilized, bool expected) =>
        EditTarget.KingdomEditable(id, alive, civilized).Should().Be(expected);

    [Theory]
    [InlineData(1, true, true)]
    [InlineData(0, true, false)]
    [InlineData(-3, true, false)]
    [InlineData(1, false, false)]
    public void CityEditableNeedsPositiveAlive(long id, bool alive, bool expected) =>
        EditTarget.CityEditable(id, alive).Should().Be(expected);
}
