using AiGodBridge.Core;
using AiGodBridge.Core.Books;
using AiGodBridge.Game;
using AiGodBridge.Game.Books;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Books;

/// <summary>
/// <c>aigod_book_set</c>: rename one book. The name follows the CONTRACTS 2.3 rule: 1 to
/// 40 characters after trimming, no control characters.
/// </summary>
[AiGodCommand]
internal sealed class BookSetCommand : AiGodCommandBase
{
    public override string Name => "aigod_book_set";

    public override string Description =>
        "Renames a book (1 to 40 characters after trimming, no control characters) the way "
        + "the game's meta windows rename objects: the name becomes custom and the old name "
        + "is kept in the object's past names. Returns the book id and its new name.";

    // Changes the world.
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("book_id", 0, long.MaxValue)
        // The length limit is checked again after trimming, because the contract's rule is
        // about the name, not the padding around it.
        .Str("name", BookName.MaxLength, minLength: BookName.MinLength)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var bookId = Args.Long(args, "book_id", 0, long.MaxValue);
        var raw = Args.Str(args, "name", int.MaxValue);
        // Validate the name before the lookup so a bad name never depends on the world.
        var name = BookName.Normalize(raw)
            ?? throw new ArgError("name", BookName.Rule);

        var book = BookMapper.Require(world, bookId);
        BookWriter.Rename(book, name);
        return BookResults.Named(book.getID(), name);
    }
}
