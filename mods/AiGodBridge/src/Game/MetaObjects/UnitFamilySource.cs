using System.Collections.Generic;
using System.Globalization;
using AiGodBridge.Core.MetaObjects;

namespace AiGodBridge.Game.MetaObjects;

internal sealed class UnitFamilySource : IFamilySource
{
    private readonly global::MapBox _world;

    public UnitFamilySource(global::MapBox world) => _world = world;

    public FamilyMember? Find(long actorId)
    {
        var actor = _world.units.get(actorId);
        return actor == null ? null : ToMember(actor);
    }

    public IEnumerable<FamilyMember> LivingChildren(IReadOnlyCollection<long> parentIds)
    {
        if (parentIds.Count == 0)
            yield break;

        var wanted = parentIds as HashSet<long> ?? new HashSet<long>(parentIds);
        foreach (var actor in _world.units)
        {
            if (actor == null || !actor.isAlive() || actor.data == null)
                continue;

            var first = actor.data.parent_id_1;
            var second = actor.data.parent_id_2;
            var linked = (first != -1L && wanted.Contains(first))
                || (second != -1L && wanted.Contains(second));
            if (linked)
                yield return ToMember(actor);
        }
    }

    private static FamilyMember ToMember(global::Actor actor)
    {
        long? kingdomId = actor.kingdom != null ? actor.kingdom.getID() : null;
        var rawName = actor.data.name;
        var name = string.IsNullOrWhiteSpace(rawName)
            ? actor.getID().ToString(CultureInfo.InvariantCulture)
            : rawName;
        return new FamilyMember(
            actor.getID(),
            name,
            actor.isAlive(),
            actor.isKing(),
            kingdomId,
            Parent(actor.data.parent_id_1),
            Parent(actor.data.parent_id_2));
    }

    private static long? Parent(long id) => id == -1L ? null : id;
}
