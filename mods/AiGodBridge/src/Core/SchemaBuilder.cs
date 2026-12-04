using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core;

public sealed class SchemaBuilder
{
    private readonly JObject _properties = new();
    private readonly JArray _required = new();

    public SchemaBuilder Int(string name, int min, int max, bool required = true) =>
        Long(name, min, max, required);

    public SchemaBuilder Long(string name, long min, long max, bool required = true) =>
        Property(name, new JObject { ["type"] = "integer", ["minimum"] = min, ["maximum"] = max }, required);

    public SchemaBuilder Float(string name, float min, float max, bool required = true) =>
        Property(name, new JObject { ["type"] = "number", ["minimum"] = min, ["maximum"] = max }, required);

    public SchemaBuilder Bool(string name, bool required = true) =>
        Property(name, new JObject { ["type"] = "boolean" }, required);

    public SchemaBuilder Str(string name, int maxLen, bool required = true, int? minLength = null)
    {
        var schema = new JObject { ["type"] = "string", ["maxLength"] = maxLen };
        if (minLength.HasValue)
            schema["minLength"] = minLength.Value;
        return Property(name, schema, required);
    }

    public SchemaBuilder Enum(string name, string[] allowed, bool required = true) =>
        Property(name, new JObject { ["type"] = "string", ["enum"] = new JArray(allowed) }, required);

    public SchemaBuilder IntList(string name, int min, int max, int maxItems, bool required = true,
        int? minItems = null) => LongList(name, min, max, maxItems, required, minItems);

    public SchemaBuilder LongList(string name, long min, long max, int maxItems, bool required = true,
        int? minItems = null) =>
        Array(name, new JObject { ["type"] = "integer", ["minimum"] = min, ["maximum"] = max },
            minItems, maxItems, required);

    public SchemaBuilder StrList(string name, int maxLen, int maxItems, bool required = true,
        int? minItems = null) =>
        Array(name, new JObject { ["type"] = "string", ["maxLength"] = maxLen }, minItems, maxItems, required);

    public SchemaBuilder Property(string name, JObject schema, bool required = true)
    {
        _properties.Add(name, schema.DeepClone());
        if (required)
            _required.Add(name);
        return this;
    }

    public JObject Build()
    {
        var schema = new JObject
        {
            ["type"] = "object",
            ["properties"] = _properties.DeepClone(),
            ["additionalProperties"] = false,
        };
        if (_required.Count > 0)
            schema["required"] = _required.DeepClone();
        return schema;
    }

    private SchemaBuilder Array(string name, JObject itemSchema, int? minItems, int maxItems, bool required)
    {
        var schema = new JObject { ["type"] = "array", ["items"] = itemSchema, ["maxItems"] = maxItems };
        if (minItems.HasValue)
            schema["minItems"] = minItems.Value;
        return Property(name, schema, required);
    }
}
