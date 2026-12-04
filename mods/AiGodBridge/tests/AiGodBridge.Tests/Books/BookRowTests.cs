using System;
using System.Linq;
using AiGodBridge.Core.Books;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Books;

public sealed class BookRowTests
{
    [Fact]
    public void EmitsEveryKeyIncludingNulls()
    {
        var row = new BookRow(7, "Edda", "fable", "Bera", null, null, 3);
        var json = row.ToJson();

        Assert.Equal(7L, (long?)json["id"]);
        Assert.Equal("Edda", (string?)json["name"]);
        Assert.Equal("fable", (string?)json["type_id"]);
        Assert.Equal("Bera", (string?)json["author_name"]);
        Assert.Equal(JTokenType.Null, json["language_name"]!.Type);
        Assert.Equal(JTokenType.Null, json["religion_name"]!.Type);
        Assert.Equal(3, (int?)json["times_read"]);
        Assert.Equal(
            new[] { "id", "name", "type_id", "author_name", "language_name", "religion_name", "times_read" },
            ((JObject)json).Properties().Select(property => property.Name).ToArray());
    }

    [Fact]
    public void KeepsLanguageAndReligionNames()
    {
        var json = new BookRow(1, "Edda", "fable", "Bera", "Old Tongue", "Sun Faith", 0).ToJson();

        Assert.Equal("Old Tongue", (string?)json["language_name"]);
        Assert.Equal("Sun Faith", (string?)json["religion_name"]);
    }

    [Fact]
    public void FallsBackForAnEmptyNameAndTrimsWhitespace()
    {
        var blank = new BookRow(42, "   ", "  ", "  ", "  ", "", -2);

        Assert.Equal("42", blank.Name);
        Assert.Equal(BookRow.Unknown, blank.TypeId);
        Assert.Equal(BookRow.Unknown, blank.AuthorName);
        Assert.Null(blank.LanguageName);
        Assert.Null(blank.ReligionName);
        Assert.Equal(0, blank.TimesRead);
    }

    [Fact]
    public void OrdersById()
    {
        var rows = new[]
        {
            new BookRow(3, "c", "fable", "x", null, null, 0),
            new BookRow(1, "a", "fable", "x", null, null, 0),
            new BookRow(2, "b", "fable", "x", null, null, 0),
        };
        var sorted = rows.ToList();
        sorted.Sort(BookRow.Compare);

        Assert.Equal(new long[] { 1, 2, 3 }, sorted.Select(row => row.Id).ToArray());
    }
}
