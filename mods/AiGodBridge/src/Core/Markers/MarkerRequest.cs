using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Markers;

// One validated aigod_marker_show call (CONTRACTS.md 2.11).
public sealed class MarkerRequest
{
    public const int MaxTextLength = 120;
    public const int MaxGodIdLength = 64;
    public const float MinDuration = 0.5f;
    public const float MaxDuration = 60f;
    public const float DefaultDuration = 4f;

    private static readonly string[] ShowArguments =
    {
        "kind", "x", "y", "actor_id", "text", "color_hex", "duration_s", "god_id",
    };

    public MarkerRequest(MarkerKind kind, int? x, int? y, long? actorId, string? text,
        int rgb, float durationSeconds, string? godId)
    {
        Kind = kind;
        X = x;
        Y = y;
        ActorId = actorId;
        Text = text;
        Rgb = rgb;
        DurationSeconds = durationSeconds;
        GodId = godId;
    }

    public MarkerKind Kind { get; }
    // Tile coordinates, set together; null when the marker follows an actor.
    public int? X { get; }
    public int? Y { get; }
    public long? ActorId { get; }
    // Cleaned text. Null for sigils.
    public string? Text { get; }
    public int Rgb { get; }
    public float DurationSeconds { get; }
    public string? GodId { get; }

    public static JObject ShowSchema => new SchemaBuilder()
        .Enum("kind", MarkerKinds.Names)
        .Int("x", int.MinValue, int.MaxValue, required: false)
        .Int("y", int.MinValue, int.MaxValue, required: false)
        .Long("actor_id", long.MinValue, long.MaxValue, required: false)
        .Str("text", MaxTextLength, required: false)
        .Property("color_hex", new JObject
        {
            ["type"] = "string", ["minLength"] = 7, ["maxLength"] = 7, ["pattern"] = "^#[0-9A-Fa-f]{6}$",
        })
        .Property("duration_s", new JObject
        {
            ["type"] = "number", ["minimum"] = MinDuration, ["maximum"] = MaxDuration,
            ["default"] = DefaultDuration,
        }, required: false)
        .Str("god_id", MaxGodIdLength, required: false)
        .Build();

    public static JObject ClearSchema => new SchemaBuilder()
        .Long("marker_id", long.MinValue, long.MaxValue, required: false)
        .Build();

    public static MarkerRequest Parse(JObject args)
    {
        RejectUnknown(args, ShowArguments);
        var kind = MarkerKinds.Parse(Args.Enum(args, "kind", MarkerKinds.Names));
        var x = Args.OptionalInt(args, "x", int.MinValue, int.MaxValue);
        var y = Args.OptionalInt(args, "y", int.MinValue, int.MaxValue);
        var actorId = Args.OptionalLong(args, "actor_id", long.MinValue, long.MaxValue);
        if (actorId.HasValue ? x.HasValue || y.HasValue : !x.HasValue || !y.HasValue)
            throw new ArgError("anchor", "provide either actor_id or both x and y");

        string? text = null;
        var rawText = Args.OptionalStr(args, "text", MaxTextLength);
        if (MarkerKinds.NeedsText(kind))
        {
            text = rawText == null ? "" : MarkerText.Clean(rawText);
            if (text.Length == 0)
                throw new ArgError("text", "is required for labels and bubbles");
        }

        var colorHex = Args.Str(args, "color_hex", 7);
        if (!MarkerText.TryParseColor(colorHex, out var rgb))
            throw new ArgError("color_hex", "must look like #RRGGBB");

        var duration = Args.Float(args, "duration_s", MinDuration, MaxDuration, DefaultDuration);
        var godId = Args.OptionalStr(args, "god_id", MaxGodIdLength);
        return new MarkerRequest(kind, x, y, actorId, text, rgb, duration, godId);
    }

    // Null means "clear every marker".
    public static long? ParseClear(JObject args)
    {
        RejectUnknown(args, new[] { "marker_id" });
        return Args.OptionalLong(args, "marker_id", long.MinValue, long.MaxValue);
    }

    private static void RejectUnknown(JObject args, string[] allowed)
    {
        foreach (var property in args.Properties())
        {
            if (System.Array.IndexOf(allowed, property.Name) < 0)
                throw new ArgError(property.Name, "unknown argument");
        }
    }
}
