using AiGodBridge.Core.Books;
using Xunit;

namespace AiGodBridge.Tests.Books;

public sealed class BookNameTests
{
    [Theory]
    [InlineData("Edda", "Edda")]
    [InlineData("  Edda  ", "Edda")]
    [InlineData("A", "A")]
    [InlineData("The Lay of Aleta", "The Lay of Aleta")]
    public void KeepsAValidNameAndTrimsIt(string raw, string expected)
    {
        Assert.Equal(expected, BookName.Normalize(raw));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("\t\n")]
    public void RejectsAnEmptyName(string? raw)
    {
        Assert.Null(BookName.Normalize(raw));
    }

    [Fact]
    public void AcceptsFortyCharactersAndRejectsFortyOne()
    {
        var longest = new string('a', BookName.MaxLength);
        Assert.Equal(longest, BookName.Normalize(longest));

        var tooLong = new string('a', BookName.MaxLength + 1);
        Assert.Null(BookName.Normalize(tooLong));
        // Padding does not count against the limit.
        Assert.Equal(longest, BookName.Normalize("   " + longest + "   "));
    }

    [Theory]
    [InlineData("Edda\u0000")]
    [InlineData("E\u0007dda")]
    [InlineData("\nEdda")]
    public void RejectsControlCharacters(string raw)
    {
        Assert.Null(BookName.Normalize(raw));
    }

    [Fact]
    public void CountsCodePointsNotUtf16Units()
    {
        // One emoji is two UTF-16 units but one character.
        var emojis = string.Concat(System.Linq.Enumerable.Repeat("\U0001F4D6", BookName.MaxLength));
        Assert.Equal(BookName.MaxLength * 2, emojis.Length);
        Assert.Equal(BookName.MaxLength, BookName.CountCharacters(emojis));
        Assert.Equal(emojis, BookName.Normalize(emojis));
    }
}
