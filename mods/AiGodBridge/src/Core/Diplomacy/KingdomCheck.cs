namespace AiGodBridge.Core.Diplomacy
{
    public readonly struct KingdomCheck
    {
        public KingdomCheck(long id, bool wild, bool alive, bool inAlliance)
        {
            Id = id;
            Wild = wild;
            Alive = alive;
            InAlliance = inAlliance;
        }

        public long Id { get; }
        public bool Wild { get; }
        public bool Alive { get; }
        public bool InAlliance { get; }
    }
}
