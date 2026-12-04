using System.Collections.Generic;

namespace AiGodBridge.Core.Markers;

public sealed class Marker
{
    public Marker(long id, MarkerRequest request, double startedAt)
    {
        Id = id;
        Request = request;
        StartedAt = startedAt;
    }

    public long Id { get; }
    public MarkerRequest Request { get; }
    public double StartedAt { get; }
    public double ExpiresAt => StartedAt + Request.DurationSeconds;
    public MarkerKind Kind => Request.Kind;

    public float AlphaAt(double now) => MarkerFade.Alpha(now - StartedAt, Request.DurationSeconds);
}

// The markers on screen. Times are seconds on any steady clock; the caller passes `now`.
// Single-threaded: commands and the renderer both run on the Unity main thread.
public sealed class MarkerStore
{
    public const int Capacity = 64;

    private readonly List<Marker> _active = new List<Marker>(Capacity);
    private long _nextId = 1;

    // Oldest first.
    public IReadOnlyList<Marker> Active => _active;
    public int Count => _active.Count;
    // Changes whenever a marker is added or removed, so the renderer can skip work.
    public int Version { get; private set; }

    public long Add(MarkerRequest request, double now)
    {
        Expire(now);
        if (_active.Count >= Capacity)
            RemoveAt(0);
        var marker = new Marker(_nextId++, request, now);
        _active.Add(marker);
        Version++;
        return marker.Id;
    }

    // Removes markers whose time is up and returns how many went.
    public int Expire(double now)
    {
        var removed = 0;
        for (var i = _active.Count - 1; i >= 0; i--)
        {
            if (now >= _active[i].ExpiresAt)
            {
                RemoveAt(i);
                removed++;
            }
        }

        return removed;
    }

    public bool Contains(long id) => IndexOf(id) >= 0;

    public bool TryRemove(long id)
    {
        var index = IndexOf(id);
        if (index < 0)
            return false;
        RemoveAt(index);
        return true;
    }

    // One marker by id, or all of them. Returns how many were removed.
    // An unknown or already expired id is "marker <id> not found".
    public int Clear(double now, long? id = null)
    {
        Expire(now);
        if (id.HasValue)
        {
            if (!TryRemove(id.Value))
                throw ArgError.NotFound("marker", id.Value);
            return 1;
        }

        var count = _active.Count;
        if (count > 0)
        {
            _active.Clear();
            Version++;
        }

        return count;
    }

    private int IndexOf(long id)
    {
        for (var i = 0; i < _active.Count; i++)
        {
            if (_active[i].Id == id)
                return i;
        }

        return -1;
    }

    private void RemoveAt(int index)
    {
        _active.RemoveAt(index);
        Version++;
    }
}
