using System;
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
            ""count"": 2,
            ""id"": 9223372036854775807,
            ""duration"": 0.1,
            ""enabled"": false,
            ""label"": ""hi"",
            ""kind"": ""sigil"",
            ""numbers"": [1, 2],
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
        Assert.Empty(Args.StrList(args, "v", @default: Array.Empty<string>()));

        Assert.Null(Args.OptionalInt(args, "v", 0, 2));
        Assert.Null(Args.OptionalLong(args, "v", 0, 2));
        Assert.Null(Args.OptionalFloat(args, "v", 0, 2));
        Assert.Null(Args.OptionalBool(args, "v"));
        Assert.Null(Args.OptionalStr(args, "v", 2));
        Assert.Null(Args.OptionalEnum(args, "v", new[] { "a" }));
        Assert.Null(Args.OptionalIntList(args, "v"));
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
    [InlineData("str_list", "null", "v")]
    [InlineData("int", "\"1\"", "v")]
    [InlineData("int", "1.0", "v")]
    [InlineData("int", "0", "v")]
    [InlineData("int", "3", "v")]
    [InlineData("long", "1.5", "v")]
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

    private static object Read(JObject args, string type) => type switch
    {
        "int" => Args.Int(args, "v", 1, 2),
        "long" => Args.Long(args, "v", long.MinValue, long.MaxValue),
        "float" => Args.Float(args, "v", 0, 2),
        "bool" => Args.Bool(args, "v"),
        "str" => Args.Str(args, "v", 2),
        "enum" => Args.Enum(args, "v", new[] { "a" }),
        "int_list" => Args.IntList(args, "v", 0, 2, 2),
        "str_list" => Args.StrList(args, "v", 2, 2),
        _ => throw new ArgumentOutOfRangeException(nameof(type)),
    };
}
