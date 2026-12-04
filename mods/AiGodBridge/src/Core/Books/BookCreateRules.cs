using System;

namespace AiGodBridge.Core.Books;

/// <summary>
/// The reasons <c>aigod_book_create</c> refuses an author, as text, so the wording is
/// testable without the game. Null means the author may write.
/// </summary>
public static class BookCreateRules
{
    /// <summary>
    /// Check the author in the order the game would fail: it needs a city (the book goes
    /// into a building of that city), and the game's <c>Book.newBook</c> reads the author's
    /// language and culture without a null check, so both must be there before the call.
    /// </summary>
    public static string? AuthorProblem(
        long actorId,
        long? cityId,
        bool hasLanguage,
        bool hasCulture,
        bool cityHasBookSlot)
    {
        if (cityId == null)
            return FormattableString.Invariant($"actor {actorId} is not civilized");
        if (!hasLanguage)
            return FormattableString.Invariant($"actor {actorId} has no language");
        if (!hasCulture)
            return FormattableString.Invariant($"actor {actorId} has no culture");
        if (!cityHasBookSlot)
            return FormattableString.Invariant($"city {cityId} has no free book slot");
        return null;
    }

    /// <summary>
    /// <c>BookManager.generateNewBook</c> returns null when no book type accepts this
    /// author; that is the game's own answer, so it is a rejection, not a crash.
    /// </summary>
    public static string NoBookType(long actorId) =>
        FormattableString.Invariant($"no book type is available for actor {actorId}");
}
