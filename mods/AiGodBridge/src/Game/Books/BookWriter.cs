using AiGodBridge.Core.Books;

namespace AiGodBridge.Game.Books;

/// <summary>
/// Writes books the way the game's own UI does.
/// </summary>
/// <remarks>
/// <c>aigod_book_create</c> calls <c>BookManager.generateNewBook</c>, exactly the call the
/// city window's "write a book" test button makes
/// (<c>CityWindow.clickTestNewBook</c>), so the new book gets a name from the type's
/// template, the cover and icon paths, the author, clan, kingdom and city names, the
/// language and religion, the happiness change for the author, and the building slot.
///
/// The decompiled 0.51.2 has no book name input: books appear as tooltips
/// (<c>BooksContainer</c> and <c>CultureBookButton</c>) and no window edits their name.
/// The rename therefore copies the non-UI side effects of the generic meta window's name
/// field (<c>WindowMetaGeneric.onNameChange</c>): mark the name as custom, then call
/// <c>setName</c>, which tracks the old name in <c>past_names</c>
/// (<c>CoreSystemObject.trackName</c>).
/// </remarks>
internal static class BookWriter
{
    /// <summary>
    /// Create a book written by <paramref name="actor"/>. The caller has already checked
    /// that the actor is alive. Returns the new book, or a rejection with the reason the
    /// game gave.
    /// </summary>
    public static global::Book Create(global::MapBox world, global::Actor actor)
    {
        var actorId = actor.getID();
        var city = actor.getCity();
        var cityAlive = city != null && city.isAlive();
        var cityId = cityAlive ? city!.getID() : (long?)null;

        // `generateNewBook` gives up without a word when the city has no building with a
        // free slot and when no book type accepts the author, so it is checked first to
        // report which one it was. `getBuildingWithBookSlot` is the game's own test.
        var problem = BookCreateRules.AuthorProblem(
            actorId,
            cityId,
            actor.hasLanguage(),
            actor.hasCulture(),
            cityAlive && city!.getBuildingWithBookSlot() != null);
        if (problem != null)
            throw new WorldRejection("GAME_REJECTED", problem);

        var manager = world.books
            ?? throw new WorldRejection("GAME_REJECTED", "the book manager is not available");
        var book = manager.generateNewBook(actor);
        if (book == null)
            throw new WorldRejection("GAME_REJECTED", BookCreateRules.NoBookType(actorId));

        return book;
    }

    /// <summary>
    /// Rename the book the way the meta window's name field does, minus the UI:
    /// <c>WindowMetaGeneric.onNameChange</c> skips an unchanged name and a dead object,
    /// marks the name as custom, then calls <c>setName</c>.
    /// </summary>
    public static void Rename(global::Book book, string name)
    {
        if (book.isRekt() || book.name == name)
            return;
        book.data.custom_name = true;
        book.setName(name);
    }
}
