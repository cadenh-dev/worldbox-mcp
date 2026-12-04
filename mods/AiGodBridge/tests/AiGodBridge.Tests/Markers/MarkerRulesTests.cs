using AiGodBridge.Core.Markers;
using Xunit;

namespace AiGodBridge.Tests.Markers;

public sealed class MarkerRulesTests
{
    [Theory]
    [InlineData(MarkerKind.Sigil, false, true)]
    [InlineData(MarkerKind.Sigil, true, true)]
    [InlineData(MarkerKind.Bubble, false, true)]
    [InlineData(MarkerKind.Bubble, true, true)]
    [InlineData(MarkerKind.Label, false, true)]
    [InlineData(MarkerKind.Label, true, false)]
    public void OnlyLabelsHideWhenTheMainUiIsHidden(MarkerKind kind, bool mainUiHidden, bool visible)
    {
        Assert.Equal(visible, MarkerKinds.IsVisible(kind, mainUiHidden));
    }

    [Fact]
    public void PerKindFlag()
    {
        Assert.True(MarkerKinds.HidesWithMainUi(MarkerKind.Label));
        Assert.False(MarkerKinds.HidesWithMainUi(MarkerKind.Sigil));
        Assert.False(MarkerKinds.HidesWithMainUi(MarkerKind.Bubble));
    }

    [Fact]
    public void NamesRoundTrip()
    {
        foreach (var name in MarkerKinds.Names)
            Assert.Equal(name, MarkerKinds.NameOf(MarkerKinds.Parse(name)));
        Assert.Throws<System.ArgumentException>(() => MarkerKinds.Parse("ring"));
        Assert.True(MarkerKinds.NeedsText(MarkerKind.Bubble));
        Assert.False(MarkerKinds.NeedsText(MarkerKind.Sigil));
    }

    [Theory]
    [InlineData("a  b", "a b")]
    [InlineData("  a\tb\r\nc  ", "a b c")]
    [InlineData("\u0001a\u0007", "a")]
    [InlineData("   ", "")]
    [InlineData("", "")]
    [InlineData("<b>bold</b>", "<b>bold</b>")]
    public void CleanTidiesWhitespace(string input, string expected)
    {
        Assert.Equal(expected, MarkerText.Clean(input));
    }

    [Theory]
    [InlineData("#000000", true, 0)]
    [InlineData("#ffffff", true, 0xffffff)]
    [InlineData("#AbCdEf", true, 0xabcdef)]
    [InlineData("#abcde", false, 0)]
    [InlineData("#abcdefg", false, 0)]
    [InlineData("abcdef0", false, 0)]
    [InlineData("#+12345", false, 0)]
    [InlineData("", false, 0)]
    [InlineData(null, false, 0)]
    public void ParsesColors(string? hex, bool ok, int expected)
    {
        Assert.Equal(ok, MarkerText.TryParseColor(hex, out var rgb));
        Assert.Equal(expected, rgb);
    }
}
