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
        {
            const int maxShown = 10;
            var message = $"must be one of: {string.Join(", ", allowed.Take(maxShown))}";
            if (allowed.Length > maxShown)
            {
                message += $", ... and {allowed.Length - maxShown} more";
                if (value.Length <= Suggest.MaxInputLength)
                {
                    var hints = Suggest.Top(value, allowed);
                    if (hints.Count > 0)
                        message += $". Did you mean: {string.Join(", ", hints)}?";
                }
            }
            throw new ArgError(name, message);
        }

        return value;
    }

    public static int[] IntList(JObject args, string name, int min = int.MinValue,
        int max = int.MaxValue, int maxItems = int.MaxValue, int[]? @default = null, int minItems = 0) =>
        OptionalIntList(args, name, min, max, maxItems, minItems) ?? @default ?? throw Missing(name);

    public static int[]? OptionalIntList(JObject args, string name, int min = int.MinValue,
        int max = int.MaxValue, int maxItems = int.MaxValue, int minItems = 0) =>
        OptionalList(args, name, minItems, maxItems, (item, field) => (int)ReadLong(item, field, min, max));

    public static long[] LongList(JObject args, string name, long min = long.MinValue,
        long max = long.MaxValue, int maxItems = int.MaxValue, long[]? @default = null, int minItems = 0) =>
        OptionalLongList(args, name, min, max, maxItems, minItems) ?? @default ?? throw Missing(name);

    public static long[]? OptionalLongList(JObject args, string name, long min = long.MinValue,
        long max = long.MaxValue, int maxItems = int.MaxValue, int minItems = 0) =>
        OptionalList(args, name, minItems, maxItems, (item, field) => ReadLong(item, field, min, max));

    public static string[] StrList(JObject args, string name, int maxLen = int.MaxValue,
        int maxItems = int.MaxValue, string[]? @default = null, int minItems = 0) =>
        OptionalStrList(args, name, maxLen, maxItems, minItems) ?? @default ?? throw Missing(name);

    public static string[]? OptionalStrList(JObject args, string name, int maxLen = int.MaxValue,
        int maxItems = int.MaxValue, int minItems = 0) =>
        OptionalList(args, name, minItems, maxItems, (item, field) => ReadString(item, field, maxLen));

    private static JToken? Present(JObject args, string name)
    {
        var token = args[name];
        return token?.Type == JTokenType.Null ? null : token;
    }

    private static long ReadLong(JToken token, string name, long min, long max)
    {
        if (token is not JValue value || token.Type is not (JTokenType.Integer or JTokenType.Float))
            throw new ArgError(name, "must be an integer");

        long number;
        if (token.Type == JTokenType.Float)
        {
            // Preserve decimal precision when the JSON reader uses decimal for float tokens.
            try
            {
                if (value.Value is decimal decimalValue)
                {
                    if (decimal.Truncate(decimalValue) != decimalValue)
                        throw new ArgError(name, "must be an integer");
                    number = (long)decimalValue;
                }
                else
                {
                    var doubleValue = (double)value;
                    if (double.IsInfinity(doubleValue) || Math.Truncate(doubleValue) != doubleValue)
                        throw new ArgError(name, "must be an integer");
                    number = checked((long)doubleValue);
                }
            }
            catch (OverflowException)
            {
                throw OutsideRange(name, min, max);
            }
        }
        else if (!long.TryParse(value.ToString(CultureInfo.InvariantCulture), NumberStyles.Integer,
                     CultureInfo.InvariantCulture, out number))
        {
            throw OutsideRange(name, min, max);
        }

        if (number < min || number > max)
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

    private static T[]? OptionalList<T>(JObject args, string name, int minItems, int maxItems,
        Func<JToken, string, T> readItem)
    {
        var token = Present(args, name);
        if (token == null)
            return null;
        if (token is not JArray array)
            throw new ArgError(name, "must be an array");
        if (array.Count < minItems)
            throw new ArgError(name, $"must have at least {minItems} items");
        if (array.Count > maxItems)
            throw new ArgError(name, $"must have at most {maxItems} items");

        var items = new T[array.Count];
        for (var i = 0; i < items.Length; i++)
            items[i] = readItem(array[i], $"{name}[{i}]");
        return items;
    }

    private static ArgError Missing(string name) => new(name, "is required");

    private static ArgError OutsideRange<T>(string name, T min, T max) =>
        new(name, FormattableString.Invariant($"must be between {min} and {max}"));
}
