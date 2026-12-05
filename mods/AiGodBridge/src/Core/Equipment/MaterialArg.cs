namespace AiGodBridge.Core.Equipment;

/// <summary>
/// The optional <c>material</c> argument of <c>aigod_actor_equip</c>.
/// </summary>
/// <remarks>
/// WorldBox 0.51.2 has no material variants to pick from: a material is part of the item
/// asset itself (<c>sword_iron</c>, <c>sword_steel</c> are two assets, each with its own
/// <c>ItemAsset.material</c> string), and the game never writes the per-item
/// <c>ItemData.material</c>. The argument stays in the schema so a caller learns why it does
/// nothing, and any value is refused instead of being silently ignored.
/// </remarks>
public static class MaterialArg
{
    /// <summary>
    /// Reject any value. <c>null</c> (the argument was omitted) passes: the item keeps the
    /// material of the asset the caller named.
    /// </summary>
    public static void RejectIfGiven(string? material)
    {
        if (material != null)
            throw new ArgError("material", "material not supported");
    }
}
