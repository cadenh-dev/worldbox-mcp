using System;
using System.Collections.Generic;

namespace AiGodBridge.Core.Actors;

/// <summary>
/// What <c>aigod_actor_traits</c> needs to know about one trait asset to predict the result
/// of adding it. The game's <c>ActorTrait</c> supplies these to <see cref="TraitPlan.Build"/>
/// through the rules lookup overload.
/// </summary>
public sealed class TraitRules
{
    /// <summary>Traits the game strips from the actor when this trait is added.</summary>
    public static readonly TraitRules None = new(Array.Empty<string>(), Array.Empty<string>());

    public TraitRules(IEnumerable<string> opposites, IEnumerable<string> removes, bool affectsMind = false)
    {
        Opposites = new List<string>(opposites);
        Removes = new List<string>(removes);
        AffectsMind = affectsMind;
    }

    /// <summary>Opposite traits, stripped because the command always adds with
    /// <c>pRemoveOpposites: true</c>.</summary>
    public IReadOnlyList<string> Opposites { get; }

    /// <summary><c>ActorTrait.traits_to_remove</c>: traits the game always strips for this one.</summary>
    public IReadOnlyList<string> Removes { get; }

    /// <summary><c>ActorTrait.affects_mind</c>: the game refuses such a trait for a strong mind.</summary>
    public bool AffectsMind { get; }

    /// <summary>
    /// The rules for a trait id. Unknown ids give <see cref="None"/>; the command validates
    /// the ids first, so this only happens for a library that changed mid-call.
    /// </summary>
    public static TraitRules LookupOrNone(Func<string, TraitRules?> lookup, string id) =>
        lookup(id) ?? None;
}

/// <summary>
/// One <c>aigod_actor_traits</c> call, planned off the game: the trait operations in the
/// order to apply them, the ids the game will refuse, and the trait set the actor ends with.
/// </summary>
/// <remarks>
/// The plan mirrors <c>Actor.addTrait(id, pRemoveOpposites: true)</c> and <c>removeTrait</c>
/// exactly: a trait the actor already has is refused; a trait that affects the mind is
/// refused for an actor with the <c>strong_mind</c> tag; an accepted add strips the trait's
/// <c>traits_to_remove</c> and then its opposites; removals run before additions; duplicate
/// ids in one list apply once, in first-seen order. A trait that is both removed and added
/// ends up present.
/// </remarks>
public sealed class TraitPlan
{
    public const string RemoveOperation = "remove";
    public const string AddOperation = "add";

    private TraitPlan(
        IReadOnlyList<PlanOperation> operations,
        IReadOnlyList<string> traits,
        IReadOnlyList<string> added,
        IReadOnlyList<string> removed,
        IReadOnlyList<string> refusedAdds)
    {
        Operations = operations;
        Traits = traits;
        Added = added;
        Removed = removed;
        RefusedAdds = refusedAdds;
    }

    /// <summary>Every operation in the order the command applies it: removals, then additions.</summary>
    public IReadOnlyList<PlanOperation> Operations { get; }

    /// <summary>The traits the actor has after every accepted operation, sorted ordinal.</summary>
    public IReadOnlyList<string> Traits { get; }

    /// <summary>Traits gained: <see cref="Traits"/> minus the traits now, sorted ordinal.</summary>
    public IReadOnlyList<string> Added { get; }

    /// <summary>
    /// Traits lost: the traits now minus <see cref="Traits"/>, sorted ordinal. This includes
    /// opposites the game strips when an add is accepted, even though nobody asked for them.
    /// </summary>
    public IReadOnlyList<string> Removed { get; }

    /// <summary>
    /// Adds <c>addTrait</c> will refuse, in request order: a trait the actor already has, or
    /// one that affects the mind of a strong-minded actor.
    /// </summary>
    public IReadOnlyList<string> RefusedAdds { get; }

    /// <summary>Removals to apply, in request order. Only traits the actor has right now.</summary>
    public IReadOnlyList<string> Remove => OperationsOf(RemoveOperation);

    /// <summary>Additions to apply, in request order.</summary>
    public IReadOnlyList<string> Add => OperationsOf(AddOperation);

    /// <summary>Plan one call. Null lists are treated as empty.</summary>
    public static TraitPlan Build(
        IEnumerable<string> current,
        IEnumerable<string>? add = null,
        IEnumerable<string>? remove = null)
    {
        return Build(current, add, remove, _ => TraitRules.None, hasStrongMind: false);
    }

    /// <summary>
    /// Plan one call against the game's trait rules.
    /// <paramref name="lookup"/> returns the rules for a trait id, or null when it is unknown.
    /// <paramref name="hasStrongMind"/> is the actor's <c>strong_mind</c> tag.
    /// </summary>
    public static TraitPlan Build(
        IEnumerable<string> current,
        IEnumerable<string>? add,
        IEnumerable<string>? remove,
        Func<string, TraitRules?> lookup,
        bool hasStrongMind)
    {
        var now = new HashSet<string>(current);
        var after = new HashSet<string>(now);
        var operations = new List<PlanOperation>();

        var seenRemove = new HashSet<string>();
        foreach (var id in remove ?? Array.Empty<string>())
        {
            if (!seenRemove.Add(id) || !after.Remove(id))
                continue;
            operations.Add(new PlanOperation(RemoveOperation, id));
        }

        var refused = new List<string>();
        var seenAdd = new HashSet<string>();
        foreach (var id in add ?? Array.Empty<string>())
        {
            if (!seenAdd.Add(id))
                continue;

            var rules = TraitRules.LookupOrNone(lookup, id);
            // The game refuses a trait the actor already has, and one that affects the mind
            // of an actor with the strong_mind tag.
            if (after.Contains(id) || (rules.AffectsMind && hasStrongMind))
            {
                refused.Add(id);
                continue;
            }

            after.ExceptWith(rules.Removes);
            after.ExceptWith(rules.Opposites);
            after.Add(id);
            operations.Add(new PlanOperation(AddOperation, id));
        }

        return new TraitPlan(
            operations,
            Sorted(after),
            Sorted(after, now),
            Sorted(now, after),
            refused);
    }

    private IReadOnlyList<string> OperationsOf(string op)
    {
        var ids = new List<string>();
        foreach (var operation in Operations)
        {
            if (operation.Op == op)
                ids.Add(operation.Id);
        }

        return ids;
    }

    private static IReadOnlyList<string> Sorted(IEnumerable<string> ids)
    {
        var list = new List<string>(ids);
        list.Sort(StringComparer.Ordinal);
        return list;
    }

    /// <summary>Ids in <paramref name="ids"/> that are not in <paramref name="other"/>.</summary>
    private static IReadOnlyList<string> Sorted(IEnumerable<string> ids, ISet<string> other)
    {
        var list = new List<string>();
        foreach (var id in ids)
        {
            if (!other.Contains(id))
                list.Add(id);
        }

        list.Sort(StringComparer.Ordinal);
        return list;
    }
}

/// <summary>One planned trait operation: <c>remove</c> or <c>add</c>, and the trait id.</summary>
public sealed class PlanOperation : IEquatable<PlanOperation>
{
    public PlanOperation(string op, string id)
    {
        Op = op;
        Id = id;
    }

    public string Op { get; }
    public string Id { get; }

    public bool Equals(PlanOperation? other) =>
        other != null && Op == other.Op && Id == other.Id;

    public override bool Equals(object? other) => Equals(other as PlanOperation);

    public override int GetHashCode() => (Op.GetHashCode() * 397) ^ Id.GetHashCode();

    public override string ToString() => $"{Op} {Id}";
}
