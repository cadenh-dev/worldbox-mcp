using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.FaithLabels;

// All reads and writes in the plugin run on Unity's main thread.
internal sealed class FaithLabelStore
{
    internal const int MaxEntries = 256;
    private const int MaxLabelLength = 96;
    private Dictionary<long, string> _kingdoms = new();
    private Dictionary<long, string> _religions = new();

    internal long ChangeCount { get; private set; }

    internal static (Dictionary<long, string> Kingdoms, Dictionary<long, string> Religions)
        Validate(JObject args)
    {
        foreach (var property in args.Properties())
        {
            if (property.Name is not ("kingdoms" or "religions"))
                throw new ArgError(property.Name, "unknown argument");
        }

        return (ReadMap(args, "kingdoms"), ReadMap(args, "religions"));
    }

    internal (int Kingdoms, int Religions) Replace(JObject args)
    {
        var (kingdoms, religions) = Validate(args);
        if (!SameLabels(_kingdoms, kingdoms) || !SameLabels(_religions, religions))
        {
            _kingdoms = kingdoms;
            _religions = religions;
            ChangeCount++;
        }

        return (_kingdoms.Count, _religions.Count);
    }

    internal void Clear()
    {
        if (_kingdoms.Count == 0 && _religions.Count == 0)
            return;

        _kingdoms.Clear();
        _religions.Clear();
        ChangeCount++;
    }

    internal bool TryGetKingdom(long id, out string? label) => _kingdoms.TryGetValue(id, out label);
    internal bool TryGetReligion(long id, out string? label) => _religions.TryGetValue(id, out label);

    private static bool SameLabels(Dictionary<long, string> before, Dictionary<long, string> after) =>
        before.Count == after.Count &&
        before.All(pair => after.TryGetValue(pair.Key, out var label) && pair.Value == label);

    private static Dictionary<long, string> ReadMap(JObject args, string name)
    {
        var labels = new Dictionary<long, string>();
        var token = args[name];
        if (token == null)
            return labels;

        if (token is not JObject map)
            throw new ArgError(name, "must be an object");
        if (map.Count > MaxEntries)
            throw new ArgError(name, $"must have at most {MaxEntries} entries");

        foreach (var pair in map.Properties())
        {
            if (pair.Name.Any(ch => ch is < '0' or > '9') ||
                !long.TryParse(pair.Name, NumberStyles.None, CultureInfo.InvariantCulture, out var id) ||
                id <= 0)
                throw new ArgError(name, "keys must be positive decimal int64 ids");

            if (pair.Value.Type != JTokenType.String)
                throw new ArgError(name, $"label for {id} must be a string");

            var label = pair.Value.Value<string>()!.Trim();
            if (label.Length is < 1 or > MaxLabelLength ||
                label.Any(ch => char.IsControl(ch) || ch is '<' or '>'))
                throw new ArgError(name,
                    $"label for {id} must have 1..{MaxLabelLength} UTF-16 code units after trimming "
                    + "and contain no control characters or angle brackets");

            labels[id] = label;
        }

        return labels;
    }
}
