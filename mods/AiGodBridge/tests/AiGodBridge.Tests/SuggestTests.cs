using System;
using AiGodBridge.Core;
using Xunit;

namespace AiGodBridge.Tests;

public sealed class SuggestTests
{
    [Fact]
    public void RanksByDistanceWithAlphabeticalTies()
    {
        var candidates = new[] { "dog", "scat", "cast", "bat", "cat", "can", "rat" };

        Assert.Equal(new[] { "cat", "bat", "can", "cast", "rat" }, Suggest.Top("cat", candidates));
        Assert.Equal(new[] { "cat", "bat" }, Suggest.Top("cat", candidates, 2));
    }

    [Fact]
    public void HandlesInsertionsDeletionsAndEmptyInputs()
    {
        Assert.Empty(Suggest.Top("wolf", Array.Empty<string>()));
        Assert.Empty(Suggest.Top("wolf", new[] { "wolf" }, 0));
        Assert.Empty(Suggest.Top("", new[] { "ab", "", "a" }));
        Assert.Empty(Suggest.Top(null, new[] { "ab", "", "a" }));
        Assert.Equal(new[] { "olf", "wolves", "" }, Suggest.Top("wolf", new[] { "", "wolves", "olf" }));
    }
}
