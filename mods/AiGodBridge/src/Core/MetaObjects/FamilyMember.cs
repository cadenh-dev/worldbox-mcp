using System;
using System.Collections.Generic;

namespace AiGodBridge.Core.MetaObjects;

public sealed class FamilyMember
{
    public FamilyMember(
        long actorId,
        string name,
        bool alive,
        bool isKing,
        long? kingdomId,
        long? parentId1,
        long? parentId2)
    {
        if (string.IsNullOrEmpty(name))
            throw new ArgumentException("name is required", nameof(name));

        ActorId = actorId;
        Name = name;
        Alive = alive;
        IsKing = isKing;
        KingdomId = kingdomId;
        ParentId1 = parentId1;
        ParentId2 = parentId2;
    }

    public long ActorId { get; }
    public string Name { get; }
    public bool Alive { get; }
    public bool IsKing { get; }
    public long? KingdomId { get; }
    public long? ParentId1 { get; }
    public long? ParentId2 { get; }
}

public readonly struct FamilyEdge : IEquatable<FamilyEdge>
{
    public FamilyEdge(long parentId, long childId)
    {
        ParentId = parentId;
        ChildId = childId;
    }

    public long ParentId { get; }
    public long ChildId { get; }

    public bool Equals(FamilyEdge other) => ParentId == other.ParentId && ChildId == other.ChildId;

    public override bool Equals(object? obj) => obj is FamilyEdge other && Equals(other);

    // net472 has no tuple hashing and no HashCode type, so mix the two ids by hand.
    public override int GetHashCode() => unchecked((ParentId.GetHashCode() * 397) ^ ChildId.GetHashCode());
}

public sealed class FamilyWalk
{
    public FamilyWalk(bool found, IReadOnlyList<FamilyMember> nodes, IReadOnlyList<FamilyEdge> edges)
    {
        Found = found;
        Nodes = nodes;
        Edges = edges;
    }

    public static FamilyWalk Missing { get; } = new(false, Array.Empty<FamilyMember>(), Array.Empty<FamilyEdge>());

    public bool Found { get; }
    public IReadOnlyList<FamilyMember> Nodes { get; }
    public IReadOnlyList<FamilyEdge> Edges { get; }
}
