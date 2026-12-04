using System.Collections.Generic;

namespace AiGodBridge.Core.Actors;

/// <summary>
/// The message and suggestions for an <c>UNKNOWN_ASSET</c> rejection, so the message text
/// and the suggestion list are testable without the game. The command layer turns this
/// into the upstream rejection.
/// </summary>
public sealed class UnknownAsset
{
    /// <summary>How many suggestions the error carries; the upstream bridge does the same.</summary>
    public const int MaxSuggestions = 5;

    private UnknownAsset(string message, IReadOnlyList<string> suggestions)
    {
        Message = message;
        Suggestions = suggestions;
    }

    public string Message { get; }
    public IReadOnlyList<string> Suggestions { get; }

    /// <summary>
    /// Build the rejection for an id that is not in <paramref name="candidates"/>.
    /// <paramref name="kind"/> names the catalog in the message, for example
    /// <c>"unknown trait 'stronk'"</c>.
    /// </summary>
    public static UnknownAsset For(string kind, string id, IEnumerable<string> candidates) =>
        new($"unknown {kind} '{id}'", Suggest.Top(id, candidates, MaxSuggestions));

    /// <summary>
    /// Build the rejection for the first id in <paramref name="ids"/> that is missing from
    /// <paramref name="candidates"/>, or null when all of them are known. The caller passes
    /// the whole request so a bad id never changes the world.
    /// </summary>
    public static UnknownAsset? FirstMissing(
        string kind,
        IEnumerable<string> ids,
        IEnumerable<string> candidates)
    {
        var known = new HashSet<string>(candidates);
        foreach (var id in ids)
        {
            if (!known.Contains(id))
                return For(kind, id, known);
        }

        return null;
    }
}
