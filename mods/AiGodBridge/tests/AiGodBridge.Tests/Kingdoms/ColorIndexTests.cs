using AiGodBridge.Core;
using AiGodBridge.Core.Kingdoms;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Kingdoms;

public sealed class ColorIndexTests
{
    [Theory]
    [InlineData(0)]
    [InlineData(7)]
    [InlineData(41)]
    public void AcceptsAnIndexInTheLibrary(int index) =>
        Assert.Null(Record.Exception(() => ColorIndex.Require(index, 42)));

    [Theory]
    [InlineData(-1)]
    [InlineData(42)]
    [InlineData(long.MinValue)]
    [InlineData(long.MaxValue)]
    public void RejectsAnIndexOutsideTheLibrary(long index)
    {
        var error = Assert.Throws<ArgError>(() => ColorIndex.Require(index, 42));
        error.Field.Should().Be("color_index");
        error.Message.Should().Be("color_index: must be between 0 and 41");
    }

    [Fact]
    public void RejectsAnyIndexWhenTheLibraryIsEmpty()
    {
        var error = Assert.Throws<ArgError>(() => ColorIndex.Require(0, 0));
        error.Message.Should().Be("color_index: no kingdom colors are available");
    }

    [Fact]
    public void RangeNamesBothEnds() =>
        ColorIndex.Range(1).Should().Be("must be between 0 and 0");
}
