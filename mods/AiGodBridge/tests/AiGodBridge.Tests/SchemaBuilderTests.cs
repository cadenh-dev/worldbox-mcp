using AiGodBridge.Core;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests;

public sealed class SchemaBuilderTests
{
    [Fact]
    public void BuildsClosedObjectSchemaWithRequiredAndOptionalFields()
    {
        var actual = new SchemaBuilder()
            .Int("count", 1, 10)
            .Long("id", 0, long.MaxValue)
            .Float("factor", 0.5f, 2)
            .Bool("enabled", required: false)
            .Str("label", 40, required: false, minLength: 1)
            .Str("note", 80, required: false)
            .Enum("mode", new[] { "fast", "slow" })
            .IntList("ids", 1, 10, maxItems: 2, required: false, minItems: 1)
            .LongList("long_ids", 0, long.MaxValue, maxItems: 20, minItems: 2)
            .StrList("names", 12, maxItems: 3, required: false, minItems: 0)
            .StrList("aliases", 12, 3, required: false)
            .Build();

        var expected = JObject.Parse(@"{
            ""type"": ""object"",
            ""properties"": {
                ""count"": {""type"": ""integer"", ""minimum"": 1, ""maximum"": 10},
                ""id"": {""type"": ""integer"", ""minimum"": 0, ""maximum"": 9223372036854775807},
                ""factor"": {""type"": ""number"", ""minimum"": 0.5, ""maximum"": 2.0},
                ""enabled"": {""type"": ""boolean""},
                ""label"": {""type"": ""string"", ""minLength"": 1, ""maxLength"": 40},
                ""note"": {""type"": ""string"", ""maxLength"": 80},
                ""mode"": {""type"": ""string"", ""enum"": [""fast"", ""slow""]},
                ""ids"": {""type"": ""array"", ""minItems"": 1, ""maxItems"": 2,
                    ""items"": {""type"": ""integer"", ""minimum"": 1, ""maximum"": 10}},
                ""long_ids"": {""type"": ""array"", ""minItems"": 2, ""maxItems"": 20,
                    ""items"": {""type"": ""integer"", ""minimum"": 0, ""maximum"": 9223372036854775807}},
                ""names"": {""type"": ""array"", ""minItems"": 0, ""maxItems"": 3,
                    ""items"": {""type"": ""string"", ""maxLength"": 12}},
                ""aliases"": {""type"": ""array"", ""maxItems"": 3,
                    ""items"": {""type"": ""string"", ""maxLength"": 12}}
            },
            ""required"": [""count"", ""id"", ""factor"", ""mode"", ""long_ids""],
            ""additionalProperties"": false
        }");

        Assert.True(JToken.DeepEquals(expected, actual), actual.ToString());
    }

    [Fact]
    public void BuildsIndependentEmptyAndPopulatedSchemas()
    {
        var builder = new SchemaBuilder();
        var empty = builder.Build();
        builder.Bool("enabled");
        var populated = builder.Build();
        ((JObject)populated["properties"]!).RemoveAll();

        Assert.Null(empty["required"]);
        Assert.Empty((JObject)empty["properties"]!);
        Assert.NotNull(builder.Build()["properties"]!["enabled"]);
    }
}
