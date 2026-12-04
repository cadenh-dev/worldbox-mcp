using System;

namespace AiGodBridge.Core.Kingdoms;

/// <summary>
/// The <c>color_index</c> argument of <c>aigod_kingdom_set</c> is an index into
/// the kingdom color library, the way the game's color picker counts its
/// swatches. The library size is game state, so the caller passes it in.
/// </summary>
public static class ColorIndex
{
    /// <summary>Reject an index the library does not have, naming the valid range.</summary>
    public static int Require(long index, int colorCount)
    {
        if (colorCount <= 0)
            throw new ArgError("color_index", "no kingdom colors are available");
        if (index < 0 || index >= colorCount)
            throw new ArgError("color_index", Range(colorCount));
        return (int)index;
    }

    /// <summary>The message a rejected index gets, for example "must be between 0 and 41".</summary>
    public static string Range(int colorCount) =>
        FormattableString.Invariant($"must be between 0 and {colorCount - 1}");
}
