using System;
using System.Collections.Generic;

namespace AiGodBridge.Core.Chronicle;

internal sealed class EventRing
{
    private readonly RawEventData[] _entries;
    private readonly object _lock = new();
    private long _latest;

    public EventRing(int capacity = 5000)
    {
        if (capacity <= 0)
            throw new ArgumentOutOfRangeException(nameof(capacity));
        _entries = new RawEventData[capacity];
    }

    public void Append(RawEventData entry)
    {
        lock (_lock)
        {
            var seq = checked(_latest + 1);
            _entries[_latest % _entries.Length] = entry.WithSequence(seq);
            _latest = seq;
        }
    }

    public (List<RawEventData> Events, long NextCursor, long Dropped) Since(
        long cursor, int limit, ISet<string>? types)
    {
        var events = new List<RawEventData>();
        lock (_lock)
        {
            var evicted = Math.Max(0, _latest - _entries.Length);
            var scanned = Math.Max(cursor, evicted);
            while (scanned < _latest && events.Count < limit)
            {
                var entry = _entries[scanned % _entries.Length];
                scanned++;
                if (types == null || types.Contains(entry.AssetId))
                    events.Add(entry);
            }
            return (events, scanned, Math.Max(0, evicted - cursor));
        }
    }
}
