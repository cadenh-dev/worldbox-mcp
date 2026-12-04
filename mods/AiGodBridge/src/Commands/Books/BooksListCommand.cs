using AiGodBridge.Core;
using AiGodBridge.Core.Books;
using AiGodBridge.Game;
using AiGodBridge.Game.Books;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.Books;

/// <summary>
/// <c>aigod_books_list</c>: one page of books, oldest id first. Book text is not in the
/// game; the hub stores it.
/// </summary>
[AiGodCommand]
internal sealed class BooksListCommand : AiGodCommandBase
{
    public override string Name => "aigod_books_list";

    public override string Description =>
        "Lists books, one page at a time, ordered by book id. Each row has the book's name, "
        + "type, author, language and religion (null when the game stored none) and how often "
        + "it was read. The game keeps no book text.";

    public override CommandCategory Category => CommandCategory.Read;

    public override JObject Schema => new SchemaBuilder()
        .Int("limit", 1, Paging.MaxLimit, required: false)
        .Int("offset", 0, int.MaxValue, required: false)
        .Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        var page = Paging.Apply(BookMapper.Rows(world), args);
        return BookResults.Page(page.Items, page.HasMore);
    }
}
