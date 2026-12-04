using System;

namespace AiGodBridge.Core.Actors;

/// <summary>Validation for the actor name argument of <c>aigod_actor_set</c>.</summary>
public static class ActorName
{
    public const int MinLength = 1;
    public const int MaxLength = 40;

    /// <summary>
    /// Trim <paramref name="value"/> and check its length. Surrounding whitespace does not
    /// count, so <c>"  Ann  "</c> is the valid name <c>Ann</c>. Returns null when the value
    /// is not a usable name; the caller turns that into <c>BAD_ARGS</c>.
    /// </summary>
    public static string? Normalize(string? value)
    {
        if (value == null)
            return null;
        foreach (var character in value)
            if (char.IsControl(character))
                return null;
        var trimmed = value.Trim();
        return CountCharacters(trimmed) is >= MinLength and <= MaxLength ? trimmed : null;
    }

    /// <summary>Characters counted the way JSON Schema's <c>maxLength</c> counts them: code points.</summary>
    public static int CountCharacters(string value)
    {
        var count = 0;
        for (var i = 0; i < value.Length; i++)
        {
            count++;
            if (char.IsSurrogatePair(value, i))
                i++;
        }

        return count;
    }
}
