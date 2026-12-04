using System.Collections.Generic;

namespace AiGodBridge.Core.MetaObjects;

public interface IFamilySource
{
    FamilyMember? Find(long actorId);

    IEnumerable<FamilyMember> LivingChildren(IReadOnlyCollection<long> parentIds);
}
