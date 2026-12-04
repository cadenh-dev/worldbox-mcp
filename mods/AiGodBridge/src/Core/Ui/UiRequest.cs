using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Ui;

public sealed class UnknownLayer : Exception
{
    public string Id { get; }
    public UnknownLayer(string id) : base($"unknown layer '{id}'") => Id = id;
}

public sealed class UiRequest
{
    public bool? MainHidden { get; }
    public IReadOnlyDictionary<string, bool> Layers { get; }

    public UiRequest(JObject args)
    {
        foreach (var field in args.Properties())
            if (field.Name != "main_hidden" && field.Name != "layers")
                throw new ArgError(field.Name, "unknown argument");

        MainHidden = Args.OptionalBool(args, "main_hidden");
        var changes = new Dictionary<string, bool>();
        Layers = changes;
        var token = args["layers"];
        if (token == null || token.Type == JTokenType.Null)
            return;
        if (token is not JObject layers)
            throw new ArgError("layers", "must be an object");

        bool enabled = false;
        foreach (var field in layers.Properties())
        {
            if (!LayerTable.ById.ContainsKey(field.Name))
                throw new UnknownLayer(field.Name);
            bool value = Args.Bool(layers, field.Name);
            if (value && enabled)
                throw new ArgError("layers", "at most one layer may be true");
            enabled |= value;
            changes.Add(field.Name, value);
        }
    }
}
