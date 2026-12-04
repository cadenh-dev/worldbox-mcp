using System;
using System.Collections.Generic;
using System.Linq;

namespace AiGodBridge.Core;

public static class Suggest
{
    internal const int MaxInputLength = 64;

    public static IReadOnlyList<string> Top(string? input, IEnumerable<string> candidates, int n = 5)
    {
        if (string.IsNullOrEmpty(input) || n <= 0)
            return Array.Empty<string>();

        var prefix = input!.Substring(0, Math.Min(input.Length, MaxInputLength));
        return candidates.Select(candidate => new { Candidate = candidate, Distance = Distance(prefix, candidate) })
            .OrderBy(match => match.Distance)
            .ThenBy(match => match.Candidate, StringComparer.Ordinal)
            .Take(n)
            .Select(match => match.Candidate)
            .ToArray();
    }

    private static int Distance(string input, string candidate)
    {
        var row = new int[input.Length + 1];
        for (var i = 0; i < row.Length; i++)
            row[i] = i;

        for (var j = 0; j < candidate.Length; j++)
        {
            var diagonal = row[0];
            row[0] = j + 1;
            for (var i = 1; i < row.Length; i++)
            {
                var substitution = diagonal + (input[i - 1] == candidate[j] ? 0 : 1);
                diagonal = row[i];
                row[i] = Math.Min(substitution, Math.Min(row[i - 1], row[i]) + 1);
            }
        }

        return row[input.Length];
    }
}
