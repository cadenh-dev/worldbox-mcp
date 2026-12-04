using System.Collections.Generic;

namespace AiGodBridge.Core.Diplomacy
{
    public readonly struct WarSides
    {
        public WarSides(IReadOnlyList<long> attackers, IReadOnlyList<long> defenders, bool active = true)
        {
            Attackers = attackers;
            Defenders = defenders;
            Active = active;
        }

        public IReadOnlyList<long> Attackers { get; }
        public IReadOnlyList<long> Defenders { get; }
        public bool Active { get; }
    }
}
