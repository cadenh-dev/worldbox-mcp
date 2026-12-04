using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Core.Books;

namespace AiGodBridge.Game.Books;

/// <summary>
/// Reads <see cref="BookRow"/> from a game <c>Book</c> and finds a book by id. Called on
/// the main thread only.
/// </summary>
internal static class BookMapper
{
    /// <summary>
    /// Every living book, ordered by id. <c>BookManager</c> is a <c>CoreSystemManager</c>,
    /// so enumerating it walks only the objects the manager still holds.
    /// </summary>
    public static List<BookRow> Rows(global::MapBox world)
    {
        var rows = new List<BookRow>();
        var manager = world.books;
        if (manager == null)
            return rows;

        foreach (var book in manager)
        {
            if (book == null || book.isRekt())
                continue;
            rows.Add(ToRow(book));
        }

        rows.Sort(BookRow.Compare);
        return rows;
    }

    public static BookRow ToRow(global::Book book)
    {
        var data = book.data;
        return new BookRow(
            book.getID(),
            data?.name,
            data?.book_type,
            data?.author_name,
            data?.language_name,
            data?.religion_name,
            data?.times_read ?? 0);
    }

    /// <summary>
    /// The book with this id. A missing book is <c>BAD_ARGS</c> with the contract message
    /// <c>"book &lt;id&gt; not found"</c> (CONTRACTS.md section 1).
    /// </summary>
    public static global::Book Require(global::MapBox world, long bookId)
    {
        var book = world.books?.get(bookId);
        if (book == null || book.isRekt())
            throw ArgError.NotFound("book", bookId);
        return book;
    }
}
