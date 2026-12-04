using System.Linq;
using AiGodBridge.Core;
using AiGodBridge.Core.Markers;
using Xunit;

namespace AiGodBridge.Tests.Markers;

public sealed class MarkerStoreTests
{
    private static MarkerRequest Request(float duration = 4f, MarkerKind kind = MarkerKind.Sigil) =>
        new MarkerRequest(kind, 1, 2, null, kind == MarkerKind.Sigil ? null : "hi", 0xff0000, duration, null);

    [Fact]
    public void IdsIncreaseAndStartAtOne()
    {
        var store = new MarkerStore();
        Assert.Equal(1, store.Add(Request(), 0));
        Assert.Equal(2, store.Add(Request(), 0));
        Assert.Equal(3, store.Add(Request(), 0));
    }

    [Fact]
    public void IdsAreNotReusedAfterClear()
    {
        var store = new MarkerStore();
        store.Add(Request(), 0);
        store.Clear(0);
        Assert.Equal(2, store.Add(Request(), 0));
    }

    [Fact]
    public void KeepsAtMost64AndDropsTheOldest()
    {
        var store = new MarkerStore();
        for (var i = 0; i < 70; i++)
            store.Add(Request(60), 0);

        Assert.Equal(64, store.Count);
        Assert.Equal(7, store.Active[0].Id);
        Assert.Equal(70, store.Active[63].Id);
        Assert.True(store.Active.Select(m => m.Id).SequenceEqual(Enumerable.Range(7, 64).Select(i => (long)i)));
    }

    [Fact]
    public void FullStoreIgnoresMarkersThatAlreadyExpired()
    {
        var store = new MarkerStore();
        for (var i = 0; i < 64; i++)
            store.Add(Request(1), 0);
        store.Add(Request(60), 0.5);
        // Nothing expired yet at 0.5 s, so the oldest one made room.
        Assert.Equal(64, store.Count);
        Assert.Equal(2, store.Active[0].Id);

        store.Add(Request(60), 2);
        // The 63 short markers expired before the new one came in.
        Assert.Equal(2, store.Count);
    }

    [Fact]
    public void ExpiresAtDurationAndReportsHowManyWent()
    {
        var store = new MarkerStore();
        store.Add(Request(1), 0);
        store.Add(Request(2), 0);

        Assert.Equal(0, store.Expire(0.99));
        Assert.Equal(1, store.Expire(1.0));
        Assert.Equal(1, store.Count);
        Assert.Equal(1, store.Expire(2.5));
        Assert.Equal(0, store.Count);
    }

    [Fact]
    public void ClearOneRemovesOnlyThatMarker()
    {
        var store = new MarkerStore();
        var first = store.Add(Request(), 0);
        var second = store.Add(Request(), 0);

        Assert.Equal(1, store.Clear(0, first));
        Assert.Equal(new[] { second }, store.Active.Select(m => m.Id).ToArray());
    }

    [Fact]
    public void ClearUnknownIdReturnsZero()
    {
        var store = new MarkerStore();
        var version = store.Version;
        Assert.Equal(0, store.Clear(0, 99));
        Assert.Equal(version, store.Version);
    }

    [Fact]
    public void ClearExpiredIdReturnsZero()
    {
        var store = new MarkerStore();
        var id = store.Add(Request(1), 0);
        Assert.Equal(0, store.Clear(5, id));
        Assert.False(store.Contains(id));
        var version = store.Version;
        Assert.Equal(0, store.Clear(5, id));
        Assert.Equal(version, store.Version);
    }

    [Fact]
    public void ClearAllReturnsTheCountAndWorksWhenEmpty()
    {
        var store = new MarkerStore();
        store.Add(Request(), 0);
        store.Add(Request(), 0);
        Assert.Equal(2, store.Clear(0));
        Assert.Equal(0, store.Count);
        Assert.Equal(0, store.Clear(0));
    }

    [Fact]
    public void ClearAllDoesNotCountMarkersThatAlreadyExpired()
    {
        var store = new MarkerStore();
        store.Add(Request(1), 0);
        store.Add(Request(10), 0);
        Assert.Equal(1, store.Clear(5));
    }

    [Fact]
    public void TryRemoveSaysWhetherAnythingWasRemoved()
    {
        var store = new MarkerStore();
        var id = store.Add(Request(), 0);
        Assert.True(store.TryRemove(id));
        Assert.False(store.TryRemove(id));
    }

    [Fact]
    public void VersionChangesOnlyWhenTheSetChanges()
    {
        var store = new MarkerStore();
        var start = store.Version;
        store.Add(Request(1), 0);
        var added = store.Version;
        Assert.NotEqual(start, added);

        store.Expire(0.5);
        Assert.Equal(added, store.Version);
        store.Expire(1);
        Assert.NotEqual(added, store.Version);

        var cleared = store.Version;
        store.Clear(2);
        Assert.Equal(cleared, store.Version);
    }
}
