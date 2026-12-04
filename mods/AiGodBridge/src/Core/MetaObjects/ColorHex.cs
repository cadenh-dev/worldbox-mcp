namespace AiGodBridge.Core.MetaObjects;

public static class ColorHex
{
    public static string? Normalize(string? raw)
    {
        if (raw == null)
            return null;

        var text = raw.Trim();
        if (text.Length == 0)
            return null;
        if (text.Length == 6 && IsHex(text))
            text = "#" + text;
        if (text.Length == 9 && text[0] == '#' && IsHex(text.Substring(1, 6)))
            text = text.Substring(0, 7);
        if (text.Length == 7 && text[0] == '#' && IsHex(text.Substring(1)))
            return text;

        return null;
    }

    private static bool IsHex(string value)
    {
        for (var i = 0; i < value.Length; i++)
        {
            var c = value[i];
            var hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
            if (!hex)
                return false;
        }

        return value.Length > 0;
    }
}
