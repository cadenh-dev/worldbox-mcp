using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Core.Actors;

/// <summary>One trait operation the game refused, with the reason the contract asks for.</summary>
public sealed class TraitRejection
{
    /// <summary>Why an add is reported as rejected: <c>addTrait</c> returned false.</summary>
    public const string GameRefused = "game refused";

    public TraitRejection(string id, string reason)
    {
        Id = id;
        Reason = reason;
    }

    public string Id { get; }
    public string Reason { get; }

    public JObject ToJson() => new() { ["id"] = Id, ["reason"] = Reason };
}

/// <summary>
/// The <c>aigod_actor_traits</c> result of CONTRACTS.md section 2.3. The lists describe
/// what actually happened, not what was asked for: a trait that was already present is in
/// <c>rejected</c> because the game refuses duplicates, and an opposite the game stripped
/// on an add shows up in <c>removed</c>. Every contract key is emitted.
/// </summary>
public sealed class TraitChangeResult
{
    private TraitChangeResult(
        IReadOnlyList<string> traits,
        IReadOnlyList<string> added,
        IReadOnlyList<string> removed,
        IReadOnlyList<TraitRejection> rejected)
    {
        Traits = traits;
        Added = added;
        Removed = removed;
        Rejected = rejected;
    }

    /// <summary>The actor's traits after the call, sorted ordinal.</summary>
    public IReadOnlyList<string> Traits { get; }

    /// <summary>Traits gained: after minus before, sorted ordinal.</summary>
    public IReadOnlyList<string> Added { get; }

    /// <summary>Traits lost: before minus after, sorted ordinal. Includes stripped opposites.</summary>
    public IReadOnlyList<string> Removed { get; }

    /// <summary>Ids the game refused, in request order.</summary>
    public IReadOnlyList<TraitRejection> Rejected { get; }

    /// <summary>
    /// Build the result from the actor's traits before and after the call, plus the ids
    /// <c>addTrait</c> declined. <c>added</c> and <c>removed</c> come from the two sets, so
    /// the game stays the authority on what the add stripped.
    /// </summary>
    public static TraitChangeResult Build(
        IEnumerable<string> before,
        IEnumerable<string> after,
        IEnumerable<string> refusedAdds)
    {
        var beforeSet = new HashSet<string>(before, StringComparer.Ordinal);
        var afterSet = new HashSet<string>(after, StringComparer.Ordinal);

        var rejected = refusedAdds
            .Distinct(StringComparer.Ordinal)
            .Select(id => new TraitRejection(id, TraitRejection.GameRefused))
            .ToList();

        return new TraitChangeResult(
            Sorted(afterSet),
            Sorted(afterSet.Where(id => !beforeSet.Contains(id))),
            Sorted(beforeSet.Where(id => !afterSet.Contains(id))),
            rejected);
    }

    public JObject ToJson() => new()
    {
        ["traits"] = new JArray(Traits),
        ["added"] = new JArray(Added),
        ["removed"] = new JArray(Removed),
        ["rejected"] = RejectedJson(),
    };

    private JArray RejectedJson()
    {
        var array = new JArray();
        foreach (var rejection in Rejected)
            array.Add(rejection.ToJson());
        return array;
    }

    private static IReadOnlyList<string> Sorted(IEnumerable<string> ids)
    {
        var list = new List<string>(ids);
        list.Sort(StringComparer.Ordinal);
        return list;
    }
}
