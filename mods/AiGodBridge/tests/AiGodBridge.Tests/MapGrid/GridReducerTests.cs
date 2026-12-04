using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using AiGodBridge.Core.MapGrid;
using Xunit;

namespace AiGodBridge.Tests.MapGrid;

public sealed class GridReducerTests
{
    [Theory]
    [InlineData(512, 512, GridSampleMode.Full)]
    [InlineData(1024, 256, GridSampleMode.Full)]
    [InlineData(513, 512, GridSampleMode.CornersAndCenter)]
    [InlineData(65536, 65536, GridSampleMode.CornersAndCenter)]
    public void ModeDependsOnTileCount(int width, int height, GridSampleMode expected)
    {
        Assert.Equal(expected, GridReducer.ModeForSize(width, height));
    }

    [Fact]
    public void CountsWaterDiscoveredByTheReader()
    {
        var water = new HashSet<string>();
        var result = GridReducer.Reduce(2, 1, 2, (x, _) =>
        {
            var id = $"ocean{x}";
            water.Add(id);
            return id;
        }, water);
        Assert.Equal("~", result.Rows[0]);
        Assert.Empty(result.Legend);
    }

    [Fact]
    public void LaterCommonIdsDisplaceAnEarlyRareId()
    {
        var result = GridReducer.Reduce(125, 1, 1, (x, _) => x == 0 ? "rare" : $"t{(x - 1) % 62}");
        Assert.Equal("?" + GridReducer.Glyphs + GridReducer.Glyphs, result.Rows[0]);
    }

    [Fact]
    public void TwoTileCellSamplesTheBottomLeftCornerTwice()
    {
        var reads = new List<(int, int)>();
        GridReducer.Reduce(2, 2, 2, (x, y) =>
        {
            reads.Add((x, y));
            return null;
        }, mode: GridSampleMode.CornersAndCenter);
        Assert.Equal(new[] { (0, 0), (1, 0), (0, 1), (1, 1), (0, 0) }, reads);
    }

    [Fact]
    public void KeepsSixtyTwoLegendGlyphs()
    {
        Assert.Equal(62, GridReducer.Glyphs.Length);
        Assert.Equal(62, GridReducer.Glyphs.Distinct().Count());
        Assert.DoesNotContain(GridReducer.WaterGlyph, GridReducer.Glyphs);
        Assert.DoesNotContain(GridReducer.EmptyGlyph, GridReducer.Glyphs);
        Assert.DoesNotContain(GridReducer.OtherGlyph, GridReducer.Glyphs);
    }

    [Fact]
    public void MajorityWinsInsideACell()
    {
        var result = Picture(2, "aabb", "aabb");

        Assert.Equal(new[] { "01" }, result.Rows);
        Assert.Equal("a", result.Legend['0']);
        Assert.Equal("b", result.Legend['1']);
    }

    [Fact]
    public void TieKeepsTheFirstSampledId()
    {
        // Sample order is increasing y, then increasing x, so the bottom-left tile is first.
        var result = Picture(2, "ab", "ba");

        Assert.Equal(new[] { "0" }, result.Rows);
        Assert.Equal("b", result.Legend['0']);
    }

    [Fact]
    public void WaterIdsShareABucketBeforeTheVote()
    {
        var water = new HashSet<string> { "w", "o" };
        var result = Picture(2, new[] { "ll", "wo" }, water);

        Assert.Equal(new[] { "~" }, result.Rows);
        Assert.Empty(result.Legend);
    }

    [Fact]
    public void EmptyAndMissingShareABucketBeforeTheLegend()
    {
        var mixed = GridReducer.Reduce(2, 1, 2, (x, _) => x == 0 ? null : "");
        Assert.Equal(new[] { "." }, mixed.Rows);
        Assert.Empty(mixed.Legend);

        var tie = Picture(2, ".a", ".a");
        Assert.Equal(new[] { "." }, tie.Rows);
    }

    [Fact]
    public void WaterAndEmptyDoNotTakeLegendGlyphs()
    {
        var water = new HashSet<string> { "w" };
        string? IdAt(int x, int y)
        {
            Assert.Equal(0, y);
            return x == 62 ? "w" : $"t{x:00}";
        }

        var result = GridReducer.Reduce(63, 1, 1, IdAt, water);

        Assert.Equal(GridReducer.Glyphs + "~", result.Rows[0]);
        Assert.Equal(62, result.Legend.Count);
        Assert.DoesNotContain('~', result.Legend.Keys);
        Assert.DoesNotContain('.', result.Legend.Keys);
        Assert.Equal("t00", result.Legend['0']);
        Assert.Equal("t61", result.Legend['Z']);
    }

    [Fact]
    public void RowsRunFromHighestYToLowest()
    {
        var result = Picture(2, "hh", "hh", "ll", "ll");

        Assert.Equal(new[] { "0", "1" }, result.Rows);
        Assert.Equal("h", result.Legend['0']);
        Assert.Equal("l", result.Legend['1']);
    }

    [Fact]
    public void RarerValuesBecomeQuestionMarks()
    {
        var result = GridReducer.Reduce(70, 1, 1, (x, _) => $"t{x:00}");

        Assert.Equal(GridReducer.Glyphs + "????????", result.Rows[0]);
        Assert.Equal(62, result.Legend.Count);
        Assert.Equal("t00", result.Legend['0']);
        Assert.Equal("t61", result.Legend['Z']);
        Assert.DoesNotContain("t62", result.Legend.Values);
        Assert.DoesNotContain('?', result.Legend.Keys);
    }

    [Fact]
    public void MoreCommonIdsTakeEarlierGlyphs()
    {
        var result = Picture(2, "aaaaaabb");

        Assert.Equal(new[] { "0001" }, result.Rows);
        Assert.Equal("a", result.Legend['0']);
        Assert.Equal("b", result.Legend['1']);
    }

    [Fact]
    public void EqualLegendCountsKeepTheEarlierCell()
    {
        var result = Picture(1, "ab");

        Assert.Equal(new[] { "01" }, result.Rows);
        Assert.Equal("a", result.Legend['0']);
        Assert.Equal("b", result.Legend['1']);
    }

    [Fact]
    public void PartialCellsStayInsideTheMap()
    {
        var reads = new List<(int X, int Y)>();
        var result = GridReducer.Reduce(3, 1, 2, (x, y) =>
        {
            if (x < 0 || y < 0 || x >= 3 || y >= 1)
                throw new InvalidOperationException($"read outside the map at {x},{y}");
            reads.Add((x, y));
            return x == 2 ? "c" : "a";
        });

        Assert.Equal(new[] { (0, 0), (1, 0), (2, 0) }, reads);
        Assert.Equal(new[] { "01" }, result.Rows);
        Assert.Equal("a", result.Legend['0']);
        Assert.Equal("c", result.Legend['1']);
    }

    [Fact]
    public void CornersAndCenterIsASeparateScan()
    {
        var water = new HashSet<string> { "w" };
        var rows = new[] { "wllw", "llll", "llll", "wllw" };
        var full = Picture(4, rows, water);
        var sampled = Picture(4, rows, water, GridSampleMode.CornersAndCenter);

        Assert.Equal(new[] { "0" }, full.Rows);
        Assert.Equal("l", full.Legend['0']);
        Assert.Equal(new[] { "~" }, sampled.Rows);
        Assert.Empty(sampled.Legend);
    }

    [Fact]
    public void LegendValuesStayTheOriginalIds()
    {
        var result = GridReducer.Reduce(1, 1, 1, (_, _) => "12");

        Assert.Equal(new[] { "0" }, result.Rows);
        Assert.Equal("12", result.Legend['0']);
    }

    [Fact]
    public void EmptyMapReturnsNoRows()
    {
        var result = GridReducer.Reduce(0, 4, 2, (_, _) => throw new InvalidOperationException("no tiles"));

        Assert.Empty(result.Rows);
        Assert.Empty(result.Legend);
    }

    [Fact]
    public void FullScanOfALargeMapStaysWellUnderTheFrameBudget()
    {
        const int size = 512;
        const int cell = 8;
        var ids = new[] { "deep_ocean", "sand", "soil_high", "mountains" };
        var map = new string[size * size];
        for (var i = 0; i < map.Length; i++)
            map[i] = ids[(i + (i / size)) % ids.Length];
        var water = new HashSet<string> { "deep_ocean" };

        string? Read(int x, int y) => map[(y * size) + x];

        // The timed call is the second one, so the limit is the scan and not the JIT.
        GridReducer.Reduce(size, size, cell, Read, water);

        var watch = Stopwatch.StartNew();
        var result = GridReducer.Reduce(size, size, cell, Read, water);
        watch.Stop();
        var fullMs = watch.Elapsed.TotalMilliseconds;

        watch.Restart();
        var sampled = GridReducer.Reduce(size, size, cell, Read, water, GridSampleMode.CornersAndCenter);
        watch.Stop();
        var sampleMs = watch.Elapsed.TotalMilliseconds;

        Console.WriteLine(
            $"GridReducer 512x512 cell 8: full {fullMs:F2} ms, corners+center {sampleMs:F2} ms");

        Assert.Equal(size / cell, result.Rows.Count);
        Assert.Equal(size / cell, result.Rows[0].Length);
        Assert.Equal(result.Rows.Count, sampled.Rows.Count);
        // The target is under 50 ms on an idle machine (printed above). The assert allows 250 ms
        // so parallel builds on a shared machine do not fail it; a real regression is far slower.
        Assert.True(fullMs < 250, $"full scan took {fullMs:F2} ms");
        Assert.True(sampleMs < 250, $"sampling scan took {sampleMs:F2} ms");
    }

    private static GridResult Picture(
        int cell,
        params string[] topDown)
    {
        return Picture(cell, topDown, null, GridSampleMode.Full);
    }

    private static GridResult Picture(
        int cell,
        string[] topDown,
        ISet<string>? water,
        GridSampleMode mode = GridSampleMode.Full)
    {
        var height = topDown.Length;
        var width = topDown[0].Length;
        return GridReducer.Reduce(width, height, cell, (x, y) =>
        {
            var glyph = topDown[height - 1 - y][x];
            return glyph == '.' ? null : glyph.ToString();
        }, water, mode);
    }
}
