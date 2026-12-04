using System.Collections.Generic;
using System.Linq;
using AiGodBridge.Core.MetaObjects;
using Xunit;

namespace AiGodBridge.Tests.MetaObjects;

public sealed class TreeWalkerTests
{
    [Fact]
    public void NodeCapIsTwoHundred()
    {
        Assert.Equal(200, TreeWalker.MaxNodes);
    }

    [Fact]
    public void MissingRootIsNotFound()
    {
        var walk = TreeWalker.Walk(new MemoryFamily(), 1, 3, 2);
        Assert.False(walk.Found);
        Assert.Empty(walk.Nodes);
        Assert.Empty(walk.Edges);
    }

    [Fact]
    public void ZeroGenerationsReturnsOnlyTheRoot()
    {
        var source = new MemoryFamily(Person(1, parent1: 2), Person(2));
        var walk = TreeWalker.Walk(source, 1, 0, 0);

        Assert.True(walk.Found);
        Assert.Equal(new[] { 1L }, Ids(walk));
        Assert.Empty(walk.Edges);
    }

    [Fact]
    public void WalksUpToTheGenerationLimitAndSkipsMissingParents()
    {
        var source = new MemoryFamily(
            Person(1, parent1: 2, parent2: 99),
            Person(2, parent1: 3),
            Person(3));
        var oneUp = TreeWalker.Walk(source, 1, 1, 0);
        var twoUp = TreeWalker.Walk(source, 1, 2, 0);

        Assert.Equal(new[] { 1L, 2L }, Ids(oneUp));
        Assert.Equal(new[] { new FamilyEdge(2, 1) }, oneUp.Edges);
        Assert.Equal(new[] { 1L, 2L, 3L }, Ids(twoUp));
        Assert.Equal(new[] { new FamilyEdge(2, 1), new FamilyEdge(3, 2) }, twoUp.Edges);
    }

    [Fact]
    public void WalksDownOnlyFromTheRootAndSkipsDeadChildren()
    {
        var source = new MemoryFamily(
            Person(1),
            Person(2, parent1: 1),
            Person(3, parent1: 2, alive: false),
            Person(4, parent1: 2),
            Person(5, parent1: 9),
            Person(6, parent1: 1));
        var walk = TreeWalker.Walk(source, 2, 1, 1);

        Assert.Equal(new[] { 2L, 1L, 4L }, Ids(walk));
        Assert.DoesNotContain(3L, Ids(walk));
        Assert.DoesNotContain(5L, Ids(walk));
        Assert.DoesNotContain(6L, Ids(walk));
        Assert.Equal(new[] { new FamilyEdge(1, 2), new FamilyEdge(2, 4) }, walk.Edges);
    }

    [Fact]
    public void IncludesADeadAncestor()
    {
        var source = new MemoryFamily(Person(1, parent1: 2), Person(2, alive: false, name: "Gone"));
        var walk = TreeWalker.Walk(source, 1, 1, 0);

        Assert.Equal(new[] { 1L, 2L }, Ids(walk));
        Assert.False(walk.Nodes[1].Alive);
        Assert.Equal("Gone", walk.Nodes[1].Name);
    }

    [Fact]
    public void CycleStopsAndRecordsBothLinks()
    {
        var source = new MemoryFamily(Person(1, parent1: 2), Person(2, parent1: 1));
        var walk = TreeWalker.Walk(source, 1, 6, 4);

        Assert.Equal(new[] { 1L, 2L }, Ids(walk));
        Assert.Equal(new[] { new FamilyEdge(2, 1), new FamilyEdge(1, 2) }, walk.Edges);
    }

    [Fact]
    public void StopsAtTheNodeCap()
    {
        var people = new List<FamilyMember> { Person(0, name: "Root") };
        for (var id = 1; id <= 250; id++)
            people.Add(Person(id, parent1: 0, name: "C" + id));

        var walk = TreeWalker.Walk(new MemoryFamily(people.ToArray()), 0, 0, 1);

        Assert.Equal(TreeWalker.MaxNodes, walk.Nodes.Count);
        Assert.Equal(0L, walk.Nodes[0].ActorId);
        Assert.Equal(Enumerable.Range(1, 199).Select(id => (long)id), walk.Nodes.Skip(1).Select(node => node.ActorId));
        Assert.Equal(199, walk.Edges.Count);
        Assert.DoesNotContain(walk.Edges, edge => edge.ChildId == 200);
    }

    [Fact]
    public void RecordsBothParentsOfOneChild()
    {
        var source = new MemoryFamily(Person(1), Person(2), Person(3, parent1: 1, parent2: 2));
        var walk = TreeWalker.Walk(source, 3, 1, 0);

        Assert.Equal(new[] { 3L, 1L, 2L }, Ids(walk));
        Assert.Equal(new[] { new FamilyEdge(1, 3), new FamilyEdge(2, 3) }, walk.Edges);
    }

    [Fact]
    public void EdgesWithEqualIdsAreEqualAndHashTheSame()
    {
        var first = new FamilyEdge(5, 9);
        var same = new FamilyEdge(5, 9);

        Assert.True(first.Equals(same));
        Assert.True(first.Equals((object)same));
        Assert.Equal(first.GetHashCode(), same.GetHashCode());
        Assert.NotEqual(first, new FamilyEdge(9, 5));
        Assert.NotEqual(first, new FamilyEdge(5, 8));
        Assert.Equal(new FamilyEdge(long.MaxValue, long.MinValue).GetHashCode(),
            new FamilyEdge(long.MaxValue, long.MinValue).GetHashCode());
    }

    [Fact]
    public void EdgeSetKeepsOneCopyOfADuplicateEdge()
    {
        var set = new HashSet<FamilyEdge> { new FamilyEdge(1, 2) };

        Assert.False(set.Add(new FamilyEdge(1, 2)));
        Assert.True(set.Add(new FamilyEdge(2, 1)));
        Assert.Equal(2, set.Count);
    }

    [Fact]
    public void SameParentTwiceRecordsOneEdge()
    {
        var up = TreeWalker.Walk(new MemoryFamily(Person(1, parent1: 2, parent2: 2), Person(2)), 1, 1, 0);
        Assert.Equal(new[] { 1L, 2L }, Ids(up));
        Assert.Equal(new[] { new FamilyEdge(2, 1) }, up.Edges);

        var down = TreeWalker.Walk(new MemoryFamily(Person(1), Person(3, parent1: 1, parent2: 1)), 1, 0, 1);
        Assert.Equal(new[] { 1L, 3L }, Ids(down));
        Assert.Equal(new[] { new FamilyEdge(1, 3) }, down.Edges);
    }

    [Fact]
    public void SelfParentIsNotALink()
    {
        var source = new MemoryFamily(Person(1, parent1: 1, parent2: 1));

        var walk = TreeWalker.Walk(source, 1, 3, 3);

        Assert.True(walk.Found);
        Assert.Equal(new[] { 1L }, Ids(walk));
        Assert.Empty(walk.Edges);
    }

    [Fact]
    public void WalksDownAcrossSeveralGenerations()
    {
        var source = new MemoryFamily(
            Person(1),
            Person(2, parent1: 1),
            Person(3, parent1: 1),
            Person(4, parent1: 2),
            Person(5, parent1: 3),
            Person(6, parent1: 4));

        var twoDown = TreeWalker.Walk(source, 1, 0, 2);
        var threeDown = TreeWalker.Walk(source, 1, 0, 3);

        Assert.Equal(new[] { 1L, 2L, 3L, 4L, 5L }, Ids(twoDown));
        Assert.Equal(
            new[] { new FamilyEdge(1, 2), new FamilyEdge(1, 3), new FamilyEdge(2, 4), new FamilyEdge(3, 5) },
            twoDown.Edges);
        Assert.Equal(new[] { 1L, 2L, 3L, 4L, 5L, 6L }, Ids(threeDown));
        Assert.Contains(new FamilyEdge(4, 6), threeDown.Edges);
    }

    [Fact]
    public void StopsAtTheNodeCapGoingUp()
    {
        // A full binary tree of ancestors: person n has parents 2n and 2n+1.
        var people = new List<FamilyMember>();
        for (var id = 1; id <= 511; id++)
            people.Add(Person(id, parent1: id <= 255 ? 2 * id : (long?)null, parent2: id <= 255 ? 2 * id + 1 : (long?)null));

        var walk = TreeWalker.Walk(new MemoryFamily(people.ToArray()), 1, 9, 0);

        Assert.Equal(TreeWalker.MaxNodes, walk.Nodes.Count);
        Assert.Equal(Enumerable.Range(1, TreeWalker.MaxNodes).Select(id => (long)id), Ids(walk));
        Assert.Equal(TreeWalker.MaxNodes - 1, walk.Edges.Count);
        Assert.DoesNotContain(walk.Edges, edge => edge.ParentId > TreeWalker.MaxNodes);
    }

    private static FamilyMember Person(
        long id,
        long? parent1 = null,
        long? parent2 = null,
        bool alive = true,
        string? name = null)
    {
        return new FamilyMember(id, name ?? "P" + id, alive, id == 1, 7, parent1, parent2);
    }

    private static IReadOnlyList<long> Ids(FamilyWalk walk) =>
        walk.Nodes.Select(node => node.ActorId).ToArray();

    private sealed class MemoryFamily : IFamilySource
    {
        private readonly Dictionary<long, FamilyMember> _people;

        public MemoryFamily(params FamilyMember[] people)
        {
            _people = people.ToDictionary(person => person.ActorId);
        }

        public FamilyMember? Find(long actorId) =>
            _people.TryGetValue(actorId, out var person) ? person : null;

        public IEnumerable<FamilyMember> LivingChildren(IReadOnlyCollection<long> parentIds)
        {
            var wanted = new HashSet<long>(parentIds);
            foreach (var person in _people.Values)
            {
                if (!person.Alive)
                    continue;
                var first = person.ParentId1 is long a && wanted.Contains(a);
                var second = person.ParentId2 is long b && wanted.Contains(b);
                if (first || second)
                    yield return person;
            }
        }
    }
}
