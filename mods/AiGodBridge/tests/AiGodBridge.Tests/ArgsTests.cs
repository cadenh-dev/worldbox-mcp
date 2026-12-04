using System;
using System.Linq;
using AiGodBridge.Core;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests;

public sealed class ArgsTests
{
    [Fact]
    public void ReadsEachTypeAtItsBounds()
    {
        var args = JObject.Parse(@"{
            ""count"": 2.0,
            ""id"": 9223372036854775807,
            ""duration"": 0.1,
            ""enabled"": false,
            ""label"": ""hi"",
            ""kind"": ""sigil"",
            ""numbers"": [1.0, 2],
            ""long_ids"": [5.0, 9223372036854775807],
            ""labels"": [""a"", ""bb""]
        }");

        Assert.Equal(2, Args.Int(args, "count", 2, 3));
        Assert.Equal(long.MaxValue, Args.Long(args, "id", 0, long.MaxValue));
        Assert.Equal(0.1f, Args.Float(args, "duration", 0.1f, 2));
        Assert.Equal(2f, Args.Float(args, "count", 0, 2));
        Assert.False(Args.Bool(args, "enabled"));
        Assert.Equal("hi", Args.Str(args, "label", 2));
        Assert.Equal("sigil", Args.Enum(args, "kind", new[] { "sigil", "label" }));
        Assert.Equal(new[] { 1, 2 }, Args.IntList(args, "numbers", 1, 2, 2));
        Assert.Equal(new[] { 5L, long.MaxValue }, Args.LongList(args, "long_ids", min: 5, minItems: 2));
        Assert.Equal(new[] { "a", "bb" }, Args.StrList(args, "labels", 2, 2));
    }

    [Theory]
    [InlineData("{}")]
    [InlineData("{\"v\": null}")]
    public void UsesDefaultsAndOptionalNullsForAbsentValues(string json)
    {
        var args = JObject.Parse(json);
        Assert.Equal(1, Args.Int(args, "v", 0, 2, 1));
        Assert.Equal(1L, Args.Long(args, "v", 0, 2, 1));
        Assert.Equal(1f, Args.Float(args, "v", 0, 2, 1));
        Assert.True(Args.Bool(args, "v", true));
        Assert.Equal("a", Args.Str(args, "v", 1, "a"));
        Assert.Equal("a", Args.Enum(args, "v", new[] { "a" }, "a"));
        Assert.Empty(Args.IntList(args, "v", @default: Array.Empty<int>()));
        Assert.Empty(Args.LongList(args, "v", @default: Array.Empty<long>()));
        Assert.Empty(Args.StrList(args, "v", @default: Array.Empty<string>()));

        Assert.Null(Args.OptionalInt(args, "v", 0, 2));
        Assert.Null(Args.OptionalLong(args, "v", 0, 2));
        Assert.Null(Args.OptionalFloat(args, "v", 0, 2));
        Assert.Null(Args.OptionalBool(args, "v"));
        Assert.Null(Args.OptionalStr(args, "v", 2));
        Assert.Null(Args.OptionalEnum(args, "v", new[] { "a" }));
        Assert.Null(Args.OptionalIntList(args, "v"));
        Assert.Null(Args.OptionalLongList(args, "v"));
        Assert.Null(Args.OptionalStrList(args, "v"));
    }

    [Theory]
    [InlineData("int", "null", "v")]
    [InlineData("long", "null", "v")]
    [InlineData("float", "null", "v")]
    [InlineData("bool", "null", "v")]
    [InlineData("str", "null", "v")]
    [InlineData("enum", "null", "v")]
    [InlineData("int_list", "null", "v")]
    [InlineData("long_list", "null", "v")]
    [InlineData("str_list", "null", "v")]
    [InlineData("int", "\"1\"", "v")]
    [InlineData("int", "1.5", "v")]
    [InlineData("int", "0", "v")]
    [InlineData("int", "3", "v")]
    [InlineData("long", "1.5", "v")]
    [InlineData("long", "\"1\"", "v")]
    [InlineData("long", "NaN", "v")]
    [InlineData("long", "Infinity", "v")]
    [InlineData("long", "9223372036854775808.0", "v")]
    [InlineData("long", "9223372036854775808", "v")]
    [InlineData("long", "-9223372036854775809", "v")]
    [InlineData("float", "true", "v")]
    [InlineData("float", "NaN", "v")]
    [InlineData("float", "Infinity", "v")]
    [InlineData("float", "1e100", "v")]
    [InlineData("float", "3.5", "v")]
    [InlineData("bool", "\"false\"", "v")]
    [InlineData("str", "1", "v")]
    [InlineData("str", "\"abc\"", "v")]
    [InlineData("enum", "true", "v")]
    [InlineData("enum", "\"A\"", "v")]
    [InlineData("int_list", "1", "v")]
    [InlineData("int_list", "[1, 1, 1]", "v")]
    [InlineData("int_list", "[1, null]", "v[1]")]
    [InlineData("int_list", "[1, 3]", "v[1]")]
    [InlineData("long_list", "[1, 2, 3]", "v")]
    [InlineData("long_list", "[1, 1.5]", "v[1]")]
    [InlineData("long_list", "[1, -1]", "v[1]")]
    [InlineData("str_list", "{}", "v")]
    [InlineData("str_list", "[\"a\", \"a\", \"a\"]", "v")]
    [InlineData("str_list", "[\"a\", 2]", "v[1]")]
    [InlineData("str_list", "[\"a\", \"abc\"]", "v[1]")]
    public void ReportsFieldForInvalidArgument(string type, string value, string field)
    {
        var args = JObject.Parse("{\"v\": " + value + "}");
        var error = Assert.Throws<ArgError>(() => Read(args, type));
        Assert.Equal(field, error.Field);
    }

    [Fact]
    public void IncludesFieldAndReasonInErrorMessage()
    {
        var args = new JObject { ["v"] = "1" };
        var error = Assert.Throws<ArgError>(() => Args.Int(args, "v", 1, 2));
        Assert.Equal("v", error.Field);
        Assert.Equal("v: must be an integer", error.Message);
    }

    [Fact]
    public void RejectsOutOfRangeOptionalValues()
    {
        var args = JObject.Parse(@"{
            ""number"": 3,
            ""label"": ""cat"",
            ""numbers"": [1, 3],
            ""labels"": [""cat""]
        }");

        Assert.Equal("number: must be between 1 and 2",
            Assert.Throws<ArgError>(() => Args.OptionalInt(args, "number", 1, 2)).Message);
        Assert.Equal("number: must be between 4 and 5",
            Assert.Throws<ArgError>(() => Args.OptionalLong(args, "number", 4, 5)).Message);
        Assert.Equal("number: must be between 0 and 2.5",
            Assert.Throws<ArgError>(() => Args.OptionalFloat(args, "number", 0, 2.5f)).Message);
        Assert.Equal("label: must have at most 2 characters",
            Assert.Throws<ArgError>(() => Args.OptionalStr(args, "label", 2)).Message);
        Assert.Equal("label: must be one of: dog",
            Assert.Throws<ArgError>(() => Args.OptionalEnum(args, "label", new[] { "dog" })).Message);
        Assert.Equal("numbers[1]: must be between 1 and 2",
            Assert.Throws<ArgError>(() => Args.OptionalIntList(args, "numbers", 1, 2)).Message);
        Assert.Equal("labels[0]: must have at most 2 characters",
            Assert.Throws<ArgError>(() => Args.OptionalStrList(args, "labels", 2)).Message);
    }

    [Fact]
    public void EnforcesMinimumStringLengthWhenSpecified()
    {
        var args = new JObject { ["v"] = "" };
        Assert.Equal("", Args.Str(args, "v", 40));
        Assert.Equal("v: length must be at least 1",
            Assert.Throws<ArgError>(() => Args.Str(args, "v", 40, minLen: 1)).Message);
        Assert.Equal("v: length must be at least 1",
            Assert.Throws<ArgError>(() => Args.OptionalStr(args, "v", 40, minLen: 1)).Message);
        Assert.Null(Args.OptionalStr(new JObject(), "v", 40, minLen: 1));
        args["v"] = "x";
        Assert.Equal("x", Args.OptionalStr(args, "v", 40, minLen: 1));
    }

    [Fact]
    public void CountsSupplementaryUnicodeAsOneCharacter()
    {
        var args = new JObject { ["v"] = "\U0001F600" };
        Assert.Equal("\U0001F600", Args.Str(args, "v", 1, minLen: 1));
        Assert.Throws<ArgError>(() => Args.Str(args, "v", 2, minLen: 2));
    }

    [Fact]
    public void ReadsIntegralFloatsWithoutLosingTheirRepresentedPrecision()
    {
        var args = new JObject
        {
            ["double"] = -9223372036854775808.0,
            ["decimal"] = 9223372036854775807.0m,
        };
        Assert.Equal(long.MinValue, Args.OptionalLong(args, "double", long.MinValue, long.MaxValue));
        Assert.Equal(long.MaxValue, Args.Long(args, "decimal", long.MinValue, long.MaxValue));
        args["decimal"] = 9007199254740992.5m;
        Assert.Equal("decimal: must be an integer",
            Assert.Throws<ArgError>(() => Args.Long(args, "decimal", 0, long.MaxValue)).Message);
    }

    [Theory]
    [InlineData("int_list")]
    [InlineData("long_list")]
    [InlineData("str_list")]
    public void EnforcesMinimumItems(string type)
    {
        var args = JObject.Parse("{\"v\": []}");
        Assert.Equal("v: must have at least 1 items",
            Assert.Throws<ArgError>(() => Read(args, type)).Message);
    }

    [Fact]
    public void CapsEnumChoicesAndIncludesTheFiveClosestHints()
    {
        var args = new JObject { ["v"] = "catx" };
        var allowed = Enumerable.Range(0, 12).Select(i => $"option{i}")
            .Concat(new[] { "cat0", "cat1", "cat2", "cat3", "cat4", "cat5" }).ToArray();
        var message = Assert.Throws<ArgError>(() => Args.Enum(args, "v", allowed)).Message;
        Assert.Equal("v: must be one of: " + string.Join(", ", allowed.Take(10))
            + ", ... and 8 more. Did you mean: cat0, cat1, cat2, cat3, cat4?", message);
    }

    [Fact]
    public void ShowsEveryEnumChoiceWithoutHintsWhenThereAreTen()
    {
        var args = new JObject { ["v"] = "typo" };
        var allowed = Enumerable.Range(0, 10).Select(i => $"option{i}").ToArray();

        var error = Assert.Throws<ArgError>(() => Args.Enum(args, "v", allowed));

        Assert.Equal("v: must be one of: " + string.Join(", ", allowed), error.Message);
    }

    [Theory]
    [InlineData(64, true)]
    [InlineData(65, false)]
    public void SkipsEnumHintsForValuesLongerThan64Characters(int valueLength, bool expectsHints)
    {
        var args = new JObject { ["v"] = new string('a', valueLength) };
        var allowed = Enumerable.Range(0, 11).Select(i => $"option{i}").ToArray();

        var error = Assert.Throws<ArgError>(() => Args.OptionalEnum(args, "v", allowed));

        Assert.StartsWith("v: must be one of: " + string.Join(", ", allowed.Take(10))
            + ", ... and 1 more", error.Message);
        Assert.Equal(expectsHints, error.Message.Contains("Did you mean:"));
    }

    [Fact]
    public void FormatsMissingObjectsWithoutAFieldPrefix()
    {
        Assert.Equal("actor 9223372036854775807 not found", ArgError.NotFound("actor", long.MaxValue).Message);
    }

    private static object Read(JObject args, string type) => type switch
    {
        "int" => Args.Int(args, "v", 1, 2),
        "long" => Args.Long(args, "v", long.MinValue, long.MaxValue),
        "float" => Args.Float(args, "v", 0, 2),
        "bool" => Args.Bool(args, "v"),
        "str" => Args.Str(args, "v", 2),
        "enum" => Args.Enum(args, "v", new[] { "a" }),
        "int_list" => Args.IntList(args, "v", 0, 2, maxItems: 2, minItems: 1),
        "long_list" => Args.LongList(args, "v", 0, long.MaxValue, maxItems: 2, minItems: 1),
        "str_list" => Args.StrList(args, "v", 2, maxItems: 2, minItems: 1),
        _ => throw new ArgumentOutOfRangeException(nameof(type)),
    };
}
