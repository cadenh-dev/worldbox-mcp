using System;
using System.Globalization;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core;

public static class Args
{
    public static int Int(JObject args, string name, int min, int max, int? @default = null) =>
        OptionalInt(args, name, min, max) ?? @default ?? throw Missing(name);

    public static int? OptionalInt(JObject args, string name, int min, int max) =>
        (int?)OptionalLong(args, name, min, max);

    public static long Long(JObject args, string name, long min, long max, long? @default = null) =>
        OptionalLong(args, name, min, max) ?? @default ?? throw Missing(name);

    public static long? OptionalLong(JObject args, string name, long min, long max) =>
        Present(args, name) is JToken token ? ReadLong(token, name, min, max) : null;

    public static float Float(JObject args, string name, float min, float max, float? @default = null) =>
        OptionalFloat(args, name, min, max) ?? @default ?? throw Missing(name);

    public static float? OptionalFloat(JObject args, string name, float min, float max)
    {
        var token = Present(args, name);
        if (token == null)
            return null;
        if (token is not JValue value || token.Type is not (JTokenType.Integer or JTokenType.Float))
            throw new ArgError(name, "must be a number");
        if (!float.TryParse(value.ToString(CultureInfo.InvariantCulture), NumberStyles.Float,
                CultureInfo.InvariantCulture, out var number)
            || float.IsNaN(number) || float.IsInfinity(number) || number < min || number > max)
            throw OutsideRange(name, min, max);

        return number;
    }

    public static bool Bool(JObject args, string name, bool? @default = null) =>
        OptionalBool(args, name) ?? @default ?? throw Missing(name);

    public static bool? OptionalBool(JObject args, string name)
    {
        var token = Present(args, name);
        if (token == null)
            return null;
        if (token.Type != JTokenType.Boolean)
            throw new ArgError(name, "must be a boolean");

        return (bool)token;
    }

    public static string Str(JObject args, string name, int maxLen, string? @default = null, int minLen = 0) =>
        OptionalStr(args, name, maxLen, minLen) ?? @default ?? throw Missing(name);

    public static string? OptionalStr(JObject args, string name, int maxLen, int minLen = 0) =>
        Present(args, name) is JToken token ? ReadString(token, name, maxLen, minLen) : null;

    public static string Enum(JObject args, string name, string[] allowed, string? @default = null) =>
        OptionalEnum(args, name, allowed) ?? @default ?? throw Missing(name);

    public static string? OptionalEnum(JObject args, string name, string[] allowed)
    {
        var value = OptionalStr(args, name, int.MaxValue);
        if (value != null && !allowed.Contains(value, StringComparer.Ordinal))
            throw new ArgError(name, $"must be one of: {string.Join(", ", allowed)}");

        return value;
    }

    public static int[] IntList(JObject args, string name, int min = int.MinValue,
        int max = int.MaxValue, int maxCount = int.MaxValue, int[]? @default = null) =>
        OptionalIntList(args, name, min, max, maxCount) ?? @default ?? throw Missing(name);

    public static int[]? OptionalIntList(JObject args, string name, int min = int.MinValue,
        int max = int.MaxValue, int maxCount = int.MaxValue) =>
        OptionalList(args, name, maxCount, (item, field) => (int)ReadLong(item, field, min, max));

    public static string[] StrList(JObject args, string name, int maxLen = int.MaxValue,
        int maxCount = int.MaxValue, string[]? @default = null) =>
        OptionalStrList(args, name, maxLen, maxCount) ?? @default ?? throw Missing(name);

    public static string[]? OptionalStrList(JObject args, string name, int maxLen = int.MaxValue,
        int maxCount = int.MaxValue) =>
        OptionalList(args, name, maxCount, (item, field) => ReadString(item, field, maxLen));

    private static JToken? Present(JObject args, string name)
    {
        var token = args[name];
        return token?.Type == JTokenType.Null ? null : token;
    }

    private static long ReadLong(JToken token, string name, long min, long max)
    {
        if (token is not JValue value || token.Type != JTokenType.Integer)
            throw new ArgError(name, "must be an integer");
        if (!long.TryParse(value.ToString(CultureInfo.InvariantCulture), NumberStyles.Integer,
                CultureInfo.InvariantCulture, out var number) || number < min || number > max)
            throw OutsideRange(name, min, max);

        return number;
    }

    private static string ReadString(JToken token, string name, int maxLen, int minLen = 0)
    {
        if (token.Type != JTokenType.String)
            throw new ArgError(name, "must be a string");
        var value = (string)token!;
        var length = 0;
        for (var i = 0; i < value.Length; i++)
        {
            if (++length > maxLen)
                throw new ArgError(name, $"must have at most {maxLen} characters");
            if (char.IsSurrogatePair(value, i))
                i++;
        }

        if (length < minLen)
            throw new ArgError(name, $"length must be at least {minLen}");

        return value;
    }

    private static T[]? OptionalList<T>(JObject args, string name, int maxCount,
        Func<JToken, string, T> readItem)
    {
        var token = Present(args, name);
        if (token == null)
            return null;
        if (token is not JArray array)
            throw new ArgError(name, "must be an array");
        if (array.Count > maxCount)
            throw new ArgError(name, $"must have at most {maxCount} items");

        var items = new T[array.Count];
        for (var i = 0; i < items.Length; i++)
            items[i] = readItem(array[i], $"{name}[{i}]");
        return items;
    }

    private static ArgError Missing(string name) => new(name, "is required");

    private static ArgError OutsideRange<T>(string name, T min, T max) =>
        new(name, FormattableString.Invariant($"must be between {min} and {max}"));
}
