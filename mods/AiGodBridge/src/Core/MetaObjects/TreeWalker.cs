using System;
using System.Collections.Generic;
using System.Linq;

namespace AiGodBridge.Core.MetaObjects;

public static class TreeWalker
{
    public const int MaxNodes = 200;

    public static FamilyWalk Walk(IFamilySource source, long rootId, int upGenerations, int downGenerations)
    {
        if (source == null)
            throw new ArgumentNullException(nameof(source));
        if (upGenerations < 0)
            throw new ArgumentOutOfRangeException(nameof(upGenerations));
        if (downGenerations < 0)
            throw new ArgumentOutOfRangeException(nameof(downGenerations));

        var root = source.Find(rootId);
        if (root == null || root.ActorId != rootId)
            return FamilyWalk.Missing;

        var nodes = new Dictionary<long, FamilyMember>();
        var order = new List<long>();
        var edges = new List<FamilyEdge>();
        var edgeKeys = new HashSet<FamilyEdge>();

        void AddNode(FamilyMember member)
        {
            if (nodes.ContainsKey(member.ActorId))
                return;
            nodes.Add(member.ActorId, member);
            order.Add(member.ActorId);
        }

        void AddEdge(long parentId, long childId)
        {
            var edge = new FamilyEdge(parentId, childId);
            if (edgeKeys.Add(edge))
                edges.Add(edge);
        }

        AddNode(root);

        var stop = false;
        var frontier = new List<FamilyMember> { root };
        for (var generation = 0; generation < upGenerations && !stop; generation++)
        {
            var next = new List<FamilyMember>();
            foreach (var person in frontier)
            {
                foreach (var parentId in new[] { person.ParentId1, person.ParentId2 })
                {
                    if (parentId is not long id || id == person.ActorId)
                        continue;
                    if (nodes.ContainsKey(id))
                    {
                        // Already in the tree: record the link and do not walk it again.
                        AddEdge(id, person.ActorId);
                        continue;
                    }

                    var parent = source.Find(id);
                    if (parent == null || parent.ActorId != id)
                        continue;
                    if (nodes.Count >= MaxNodes)
                    {
                        stop = true;
                        break;
                    }

                    AddNode(parent);
                    AddEdge(id, person.ActorId);
                    next.Add(parent);
                }

                if (stop)
                    break;
            }

            frontier = next;
            if (frontier.Count == 0)
                break;
        }

        stop = false;
        frontier = new List<FamilyMember> { root };
        for (var generation = 0; generation < downGenerations && !stop; generation++)
        {
            var parentIds = new HashSet<long>(frontier.Select(person => person.ActorId));
            var children = source.LivingChildren(parentIds).OrderBy(child => child.ActorId).ToList();
            var next = new List<FamilyMember>();
            foreach (var child in children)
            {
                if (child == null || !child.Alive)
                    continue;

                var links = ParentLinks(child, parentIds);
                if (links.Count == 0)
                    continue;
                if (nodes.ContainsKey(child.ActorId))
                {
                    foreach (var parentId in links)
                        AddEdge(parentId, child.ActorId);
                    continue;
                }

                if (nodes.Count >= MaxNodes)
                {
                    stop = true;
                    break;
                }

                AddNode(child);
                foreach (var parentId in links)
                    AddEdge(parentId, child.ActorId);
                next.Add(child);
            }

            frontier = next;
            if (frontier.Count == 0)
                break;
        }

        var walked = new List<FamilyMember>(order.Count);
        foreach (var id in order)
            walked.Add(nodes[id]);
        return new FamilyWalk(true, walked, edges);
    }

    private static List<long> ParentLinks(FamilyMember child, HashSet<long> parentIds)
    {
        var links = new List<long>(2);
        // A person listed as their own parent is not a family link.
        if (child.ParentId1 is long first && first != child.ActorId && parentIds.Contains(first))
            links.Add(first);
        if (child.ParentId2 is long second && second != child.ActorId && parentIds.Contains(second)
            && second != child.ParentId1)
            links.Add(second);
        return links;
    }
}
