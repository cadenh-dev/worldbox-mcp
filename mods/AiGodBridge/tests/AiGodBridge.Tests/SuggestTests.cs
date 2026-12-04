using System;
using System.Linq;
using System.Threading.Tasks;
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
    public async Task RanksUsingOnlyTheFirst64CharactersOfLargeInputs()
    {
        var prefix = new string('a', 64);
        var input = prefix + new string('b', 1024 * 1024 - prefix.Length);
        var candidates = Enumerable.Range(0, 298).Select(i => $"option{i:D3}")
            .Append(prefix + "b").Append(prefix).ToArray();

        var suggestions = await Task.Run(() => Suggest.Top(input, candidates, 2))
            .WaitAsync(TimeSpan.FromSeconds(10));

        Assert.Equal(new[] { prefix, prefix + "b" }, suggestions);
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
