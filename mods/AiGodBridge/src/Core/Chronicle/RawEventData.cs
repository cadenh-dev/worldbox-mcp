using System.Collections.Generic;

namespace AiGodBridge.Core.Chronicle;

internal sealed class RawEventData
{
    public RawEventData(string assetId, double gameTime, int year, string? special1 = null,
        string? special2 = null, string? special3 = null, long? unitId = null,
        long? kingdomId = null, int? x = null, int? y = null)
    {
        AssetId = assetId;
        GameTime = gameTime;
        Year = year;
        Special1 = special1;
        Special2 = special2;
        Special3 = special3;
        UnitId = unitId;
        KingdomId = kingdomId;
        X = x;
        Y = y;
    }

    public long Seq { get; private set; }
    public string AssetId { get; }
    public double GameTime { get; }
    public int Year { get; }
    public string? Special1 { get; }
    public string? Special2 { get; }
    public string? Special3 { get; }
    public long? UnitId { get; }
    public long? KingdomId { get; }
    public int? X { get; }
    public int? Y { get; }

    public RawEventData WithSequence(long seq)
    {
        var copy = (RawEventData)MemberwiseClone();
        copy.Seq = seq;
        return copy;
    }

    public Dictionary<string, object?> ToResult() => new()
    {
        ["seq"] = Seq, ["asset_id"] = AssetId, ["game_time"] = GameTime, ["year"] = Year,
        ["special1"] = Special1, ["special2"] = Special2, ["special3"] = Special3,
        ["unit_id"] = UnitId, ["kingdom_id"] = KingdomId, ["x"] = X, ["y"] = Y,
    };
}
