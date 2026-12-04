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
    public void FourWritersAssignUniqueContiguousSequences()
    {
        var ring = new EventRing();
        using var gate = new Barrier(4);
        var threads = Enumerable.Range(0, 4).Select(index => new Thread(() =>
        {
            gate.SignalAndWait();
            for (int i = 0; i < 200; i++)
                ring.Append(Entry(index.ToString()));
        })).ToList();
        foreach (var thread in threads)
            thread.Start();
        foreach (var thread in threads)
            thread.Join();
        Assert.Equal(Enumerable.Range(1, 800).Select(i => (long)i),
            ring.Since(0, 1000, null).Events.Select(e => e.Seq));
    }
}
