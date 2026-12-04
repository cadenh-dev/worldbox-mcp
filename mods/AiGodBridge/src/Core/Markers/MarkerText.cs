using System;
using System.Globalization;
using System.Text;

namespace AiGodBridge.Core.Markers;

public static class MarkerText
{
    // Control characters become spaces and runs of spaces collapse, so a marker is one
    // tidy paragraph that the renderer wraps itself.
    public static string Clean(string text)
    {
        var builder = new StringBuilder(text.Length);
        var pendingSpace = false;
        foreach (var ch in text)
        {
            if (char.IsControl(ch) || char.IsWhiteSpace(ch))
            {
                pendingSpace = builder.Length > 0;
                continue;
            }

            if (pendingSpace)
                builder.Append(' ');
            pendingSpace = false;
            builder.Append(ch);
        }

        return builder.ToString();
    }

    public static bool TryParseColor(string? hex, out int rgb)
    {
        rgb = 0;
        if (hex == null || hex.Length != 7 || hex[0] != '#')
            return false;
        for (var i = 1; i < 7; i++)
        {
            if (!Uri.IsHexDigit(hex[i]))
                return false;
        }

        rgb = int.Parse(hex.Substring(1), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture);
        return true;
    }
}
