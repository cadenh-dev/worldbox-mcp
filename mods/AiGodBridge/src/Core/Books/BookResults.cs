using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Books;

/// <summary>The result objects of CONTRACTS.md 2.8.</summary>
public static class BookResults
{
    /// <summary><c>aigod_books_list</c>: one page of rows plus <c>has_more</c>.</summary>
    public static JObject Page(IReadOnlyList<BookRow> rows, bool hasMore)
    {
        if (rows == null)
            throw new ArgumentNullException(nameof(rows));

        var array = new JArray();
        foreach (var row in rows)
            array.Add(row.ToJson());
        return new JObject
        {
            ["books"] = array,
            ["has_more"] = hasMore,
        };
    }

    /// <summary><c>aigod_book_create</c> and <c>aigod_book_set</c>.</summary>
    public static JObject Named(long bookId, string name)
    {
        if (name == null)
            throw new ArgumentNullException(nameof(name));
        return new JObject
        {
            ["book_id"] = bookId,
            ["name"] = name,
        };
    }
}
