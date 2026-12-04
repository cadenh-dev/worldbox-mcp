using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using AiGodBridge.Core.Chronicle;
using Xunit;

namespace AiGodBridge.Tests.Chronicle;

public class EventRingTests
{
    private static RawEventData Entry(string id) => new(id, 60, 2);

    [Fact]
    public void OverflowCountsMissedEventsAndRetainsSequenceOrder()
    {
        var ring = new EventRing(3);
        var entry = Entry("test");
        for (int i = 0; i < 6; i++)
            ring.Append(entry);
        var first = ring.Since(1, 2, null);
        Assert.Equal(new long[] { 4, 5 }, first.Events.Select(e => e.Seq));
        Assert.Equal(2, first.Dropped);
        Assert.Equal(5, first.NextCursor);
        var next = ring.Since(first.NextCursor, 2, null);
        Assert.Equal(6, Assert.Single(next.Events).Seq);
        Assert.Equal(0, next.Dropped);
        Assert.Equal(20, ring.Since(20, 2, null).NextCursor);
    }

    [Fact]
    public void FilterAdvancesOnlyOverScannedEntries()
    {
        var ring = new EventRing();
        foreach (var id in new[] { "other", "war", "other", "war", "other" })
            ring.Append(Entry(id));
        var types = new HashSet<string> { "war" };
        var first = ring.Since(0, 1, types);
        Assert.Equal(2, Assert.Single(first.Events).Seq);
        Assert.Equal(2, first.NextCursor);
        var second = ring.Since(2, 20, types);
        Assert.Equal(4, Assert.Single(second.Events).Seq);
        Assert.Equal(5, second.NextCursor);
        var misses = ring.Since(4, 20, types);
        Assert.Empty(misses.Events);
        Assert.Equal(5, misses.NextCursor);
    }

    [Fact]
    public void ResultIncludesAllOptionalKeysEvenWhenNull()
    {
        var result = Entry("test").WithSequence(3).ToResult();
        Assert.Equal(11, result.Count);
        Assert.Equal(3L, result["seq"]);
        Assert.Equal("test", result["asset_id"]);
        Assert.Equal(60d, result["game_time"]);
        Assert.Equal(2, result["year"]);
        foreach (var key in new[] { "special1", "special2", "special3", "unit_id", "kingdom_id", "x", "y" })
            Assert.Null(result[key]);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(-1)]
    public void NonpositiveCapacityThrows(int capacity)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => new EventRing(capacity));
    }

    [Fact]
    public void DefaultCapacityRetainsLastFiveThousand()
    {
        var ring = new EventRing();
        for (int i = 0; i < 5001; i++)
            ring.Append(Entry("test"));
        var page = ring.Since(0, 5001, null);
        Assert.Equal(5000, page.Events.Count);
        Assert.Equal(1, page.Dropped);
        Assert.Equal(2, page.Events[0].Seq);
    }

    [Fact]
    public void ReaderPagesThroughFourConcurrentWriters()
    {
        var ring = new EventRing();
        using var gate = new Barrier(5);
        var threads = Enumerable.Range(0, 4).Select(index => new Thread(() =>
        {
            ring.Append(Entry(index.ToString()));
            gate.SignalAndWait();
            for (int i = 1; i < 200; i++)
                ring.Append(Entry(index.ToString()));
        })).ToList();
        foreach (var thread in threads)
            thread.Start();
        var first = ring.Since(0, 3, null);
        gate.SignalAndWait();
        long cursor = 0;
        var page = first;
        do
        {
            foreach (var entry in page.Events)
                Assert.Equal(++cursor, entry.Seq);
            Assert.Equal(cursor, page.NextCursor);
            Assert.Equal(0, page.Dropped);
            page = ring.Since(cursor, 7, null);
        } while (page.Events.Count > 0 || threads.Any(thread => thread.IsAlive));

        foreach (var thread in threads)
            thread.Join();
        foreach (var entry in ring.Since(cursor, 800, null).Events)
            Assert.Equal(++cursor, entry.Seq);
        Assert.Equal(800, cursor);
    }
}
