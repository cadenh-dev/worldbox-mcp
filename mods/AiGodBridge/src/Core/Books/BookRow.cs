using System.Globalization;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Books;

/// <summary>
/// One row of <c>aigod_books_list</c>. The game keeps no book text, so a row is the
/// bibliographic facts only: who wrote it, which type, in which language and religion,
/// and how often it was read.
/// </summary>
public sealed class BookRow
{
    /// <summary>
    /// Stands in for a name, type or author the save left empty. CONTRACTS.md 2.8 asks for
    /// a non-empty value for those three, and the game fills all of them when it writes a
    /// book; the fallback only keeps a damaged save serializable.
    /// </summary>
    public const string Unknown = "unknown";

    public BookRow(
        long id,
        string? name,
        string? typeId,
        string? authorName,
        string? languageName,
        string? religionName,
        int timesRead)
    {
        Id = id;
        Name = Value(name) ?? id.ToString(CultureInfo.InvariantCulture);
        TypeId = Value(typeId) ?? Unknown;
        AuthorName = Value(authorName) ?? Unknown;
        LanguageName = Value(languageName);
        ReligionName = Value(religionName);
        // CONTRACTS.md 2.8 says the count is not negative; the game only adds to it.
        TimesRead = timesRead < 0 ? 0 : timesRead;
    }

    public long Id { get; }
    public string Name { get; }
    public string TypeId { get; }
    public string AuthorName { get; }

    /// <summary>Null when the game stored no language; the contract wants an explicit null.</summary>
    public string? LanguageName { get; }

    /// <summary>Null when the game stored no religion; the contract wants an explicit null.</summary>
    public string? ReligionName { get; }

    public int TimesRead { get; }

    /// <summary>Every key of CONTRACTS.md 2.8, with an explicit null for no value.</summary>
    public JObject ToJson() => new()
    {
        ["id"] = Id,
        ["name"] = Name,
        ["type_id"] = TypeId,
        ["author_name"] = AuthorName,
        ["language_name"] = Text(LanguageName),
        ["religion_name"] = Text(ReligionName),
        ["times_read"] = TimesRead,
    };

    /// <summary>The stable order of <c>aigod_books_list</c>: book id, oldest first.</summary>
    public static int Compare(BookRow left, BookRow right) => left.Id.CompareTo(right.Id);

    private static JToken Text(string? value) =>
        value == null ? JValue.CreateNull() : new JValue(value);

    private static string? Value(string? raw)
    {
        if (raw == null)
            return null;
        var text = raw.Trim();
        return text.Length == 0 ? null : text;
    }
}
