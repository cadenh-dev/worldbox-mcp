using System;
using AiGodBridge.Core.Books;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Books;

public sealed class BookResultsTests
{
    [Fact]
    public void PageKeepsHasMoreAndEveryRow()
    {
        var rows = new[]
        {
            new BookRow(1, "Edda", "fable", "Bera", "Tongue", "Faith", 4),
            new BookRow(2, "Saga", "fable", "Cael", null, null, 0),
        };
        var page = BookResults.Page(rows, true);

        Assert.True((bool?)page["has_more"]);
        var books = (JArray)page["books"]!;
        Assert.Equal(2, books.Count);
        Assert.Equal("Edda", (string?)books[0]!["name"]);
        Assert.Equal("Saga", (string?)books[1]!["name"]);
    }

    [Fact]
    public void PageWithNoRowsIsAnEmptyArray()
    {
        var page = BookResults.Page(Array.Empty<BookRow>(), false);

        Assert.Empty((JArray)page["books"]!);
        Assert.False((bool?)page["has_more"]);
    }

    [Fact]
    public void NamedReportsTheBookAndItsNewName()
    {
        var result = BookResults.Named(12, "New Title");

        Assert.Equal(12L, (long?)result["book_id"]);
        Assert.Equal("New Title", (string?)result["name"]);
        Assert.Equal(2, result.Count);
    }
}
