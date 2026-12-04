using AiGodBridge.Core;
using AiGodBridge.Core.Books;
using AiGodBridge.Game;
using AiGodBridge.Game.Actors;
using AiGodBridge.Game.Books;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Books;

/// <summary>
/// <c>aigod_book_create</c>: a living, civilized author writes a book. The game picks the
/// type and the title, so the result reports what it chose.
/// </summary>
[AiGodCommand]
internal sealed class BookCreateCommand : AiGodCommandBase
{
    public override string Name => "aigod_book_create";

    public override string Description =>
        "Makes an actor write a book, the same way the game's city window does. The author "
        + "must be alive and civilized: it needs a city with a free book slot, a language and "
        + "a culture. The game chooses the book type and the title, so the result reports "
        + "them. The game keeps no book text.";

    // Adds a book to the world.
    public override CommandCategory Category => CommandCategory.Action;

    public override JObject Schema => new SchemaBuilder()
        .Long("author_actor_id", 0, long.MaxValue)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var actorId = Args.Long(args, "author_actor_id", 0, long.MaxValue);

        // A dead or unknown author is "actor N not found", the same as every actor command.
        var actor = ActorLookup.Require(world, actorId);
        var book = BookWriter.Create(world, actor);
        return BookResults.Named(book.getID(), BookMapper.ToRow(book).Name);
    }
}
