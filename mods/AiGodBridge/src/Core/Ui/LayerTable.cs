using System.Collections.Generic;
using System.Linq;

namespace AiGodBridge.Core.Ui;

public sealed class Layer
{
    public string Id { get; }
    public string Power { get; }
    public string Setting => "map_" + Power;
    public bool HasDisplayMode { get; }

    internal Layer(string id, string power, bool hasDisplayMode = true)
    {
        Id = id;
        Power = power;
        HasDisplayMode = hasDisplayMode;
    }
}

public static class LayerTable
{
    public static readonly IReadOnlyDictionary<string, Layer> ById = new[]
    {
        new Layer("kingdoms", "kingdom_layer"),
        new Layer("cities", "city_layer"),
        new Layer("clans", "clan_layer"),
        new Layer("religions", "religion_layer"),
        new Layer("cultures", "culture_layer"),
        new Layer("subspecies", "subspecies_layer"),
        new Layer("families", "family_layer"),
        new Layer("languages", "language_layer"),
        new Layer("alliances", "alliance_layer", false),
        new Layer("armies", "army_layer", false),
    }.ToDictionary(layer => layer.Id);
}
