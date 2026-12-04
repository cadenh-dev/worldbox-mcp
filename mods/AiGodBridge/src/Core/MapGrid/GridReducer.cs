using System;
using System.Collections.Generic;
using System.Text;

namespace AiGodBridge.Core.MapGrid;

/// <summary>How many tiles inside a cell are read.</summary>
public enum GridSampleMode
{
    /// <summary>Every tile in the cell.</summary>
    Full,

    /// <summary>The four corners, then the center. The center is read again when it lands on a corner.</summary>
    CornersAndCenter,
}

/// <summary>Character rows and the legend that explains them.</summary>
public sealed class GridResult
{
    public GridResult(IReadOnlyList<string> rows, IReadOnlyDictionary<char, string> legend)
    {
        Rows = rows;
        Legend = legend;
    }

    public IReadOnlyList<string> Rows { get; }

    public IReadOnlyDictionary<char, string> Legend { get; }
}

/// <summary>
/// Collapses a tile map into a character grid.
/// Water ids share one bucket and empty ids share one, before the vote.
/// A tie keeps the bucket sampled first. Cells are visited from the top row
/// downward and left to right; inside a cell, y increases, then x.
/// Text rows run from the highest y band to the lowest.
/// </summary>
public static class GridReducer
{
    public const char WaterGlyph = '~';
    public const char EmptyGlyph = '.';
    public const char OtherGlyph = '?';
    public const string Glyphs = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";

    private const string EmptyKey = "\0.";
    private const string WaterKey = "\0~";

    public const int FullScanMaxTiles = 512 * 512;

    public static GridSampleMode ModeForSize(int width, int height) =>
        (long)width * height <= FullScanMaxTiles ? GridSampleMode.Full : GridSampleMode.CornersAndCenter;

    /// <summary>The reader may add to waterIds before returning a sampled id.</summary>
    public static GridResult Reduce(
        int width,
        int height,
        int cell,
        Func<int, int, string?> idAt,
        ISet<string>? waterIds = null,
        GridSampleMode mode = GridSampleMode.Full)
    {
        if (width < 0)
            throw new ArgumentOutOfRangeException(nameof(width));
        if (height < 0)
            throw new ArgumentOutOfRangeException(nameof(height));
        if (cell < 1)
            throw new ArgumentOutOfRangeException(nameof(cell));
        if (idAt == null)
            throw new ArgumentNullException(nameof(idAt));

        var columns = width == 0 ? 0 : (width + cell - 1) / cell;
        var rowCount = height == 0 ? 0 : (height + cell - 1) / cell;
        if (columns == 0 || rowCount == 0)
            return new GridResult(Array.Empty<string>(), new Dictionary<char, string>());

        var winners = new string[rowCount * columns];
        var winCount = new Dictionary<string, int>(StringComparer.Ordinal);
        var firstSeen = new Dictionary<string, int>(StringComparer.Ordinal);
        var counts = new Dictionary<string, int>(StringComparer.Ordinal);
        var order = new List<string>();
        var seen = 0;

        for (var row = 0; row < rowCount; row++)
        {
            var band = rowCount - 1 - row;
            var y0 = band * cell;
            var y1 = Math.Min(y0 + cell, height) - 1;
            for (var column = 0; column < columns; column++)
            {
                var x0 = column * cell;
                var x1 = Math.Min(x0 + cell, width) - 1;
                var winner = Majority(x0, x1, y0, y1, idAt, waterIds, mode, counts, order);
                winners[row * columns + column] = winner;
                if (winner == EmptyKey || winner == WaterKey)
                    continue;

                if (winCount.TryGetValue(winner, out var wins))
                    winCount[winner] = wins + 1;
                else
                    winCount[winner] = 1;

                if (!firstSeen.ContainsKey(winner))
                    firstSeen[winner] = seen;
                seen++;
            }
        }

        var ranked = new List<string>(winCount.Keys);
        ranked.Sort((left, right) =>
        {
            var byCount = winCount[right].CompareTo(winCount[left]);
            return byCount != 0 ? byCount : firstSeen[left].CompareTo(firstSeen[right]);
        });

        var glyphOf = new Dictionary<string, char>(StringComparer.Ordinal);
        var legend = new Dictionary<char, string>();
        var kept = Math.Min(Glyphs.Length, ranked.Count);
        for (var i = 0; i < kept; i++)
        {
            var glyph = Glyphs[i];
            var id = ranked[i];
            glyphOf[id] = glyph;
            legend[glyph] = id;
        }

        var rows = new string[rowCount];
        var builder = new StringBuilder(columns);
        for (var row = 0; row < rowCount; row++)
        {
            builder.Clear();
            for (var column = 0; column < columns; column++)
            {
                var winner = winners[row * columns + column];
                if (winner == WaterKey)
                    builder.Append(WaterGlyph);
                else if (winner == EmptyKey)
                    builder.Append(EmptyGlyph);
                else if (glyphOf.TryGetValue(winner, out var glyph))
                    builder.Append(glyph);
                else
                    builder.Append(OtherGlyph);
            }

            rows[row] = builder.ToString();
        }

        return new GridResult(rows, legend);
    }

    private static string Majority(
        int x0,
        int x1,
        int y0,
        int y1,
        Func<int, int, string?> idAt,
        ISet<string>? waterIds,
        GridSampleMode mode,
        Dictionary<string, int> counts,
        List<string> order)
    {
        counts.Clear();
        order.Clear();

        void Add(int x, int y)
        {
            var key = Classify(idAt(x, y), waterIds);
            if (counts.TryGetValue(key, out var count))
            {
                counts[key] = count + 1;
                return;
            }

            counts[key] = 1;
            order.Add(key);
        }

        if (mode == GridSampleMode.CornersAndCenter)
        {
            Add(x0, y0);
            Add(x1, y0);
            Add(x0, y1);
            Add(x1, y1);
            Add(x0 + ((x1 - x0) / 2), y0 + ((y1 - y0) / 2));
        }
        else
        {
            for (var y = y0; y <= y1; y++)
            {
                for (var x = x0; x <= x1; x++)
                    Add(x, y);
            }
        }

        var best = order[0];
        var bestCount = counts[best];
        for (var i = 1; i < order.Count; i++)
        {
            var key = order[i];
            var count = counts[key];
            if (count > bestCount)
            {
                best = key;
                bestCount = count;
            }
        }

        return best;
    }

    private static string Classify(string? id, ISet<string>? waterIds)
    {
        if (id == null || id.Length == 0)
            return EmptyKey;
        if (waterIds != null && waterIds.Contains(id))
            return WaterKey;
        return id;
    }
}
