using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Core.Laws;

namespace AiGodBridge.Game.Laws;

/// <summary>
/// Reads and sets world laws the way the laws window does.
/// </summary>
/// <remarks>
/// The window's toggle (`WorldLawElement.click`) runs this chain:
/// a premium law without premium opens the premium window instead of toggling,
/// then read `world_laws.dict[id].boolVal`, flip it (`can_turn_off` false only turns on),
/// invoke `WorldLawAsset.on_state_enabled` when the law goes from off to on,
/// call `WorldLaws.updateCaches`, then invoke `PlayerOptionData.on_switch`.
/// We follow the same chain: `updateCaches` refreshes the `isEnabled()` cache every
/// game system reads, and `on_switch`/`on_state_enabled` are what stop wars when
/// diplomacy is turned off, stop monster attacks, mark a cursed world and so on.
/// </remarks>
internal static class LawSwitches
{
    /// <summary>The law store of the loaded world.</summary>
    public static WorldLaws Require()
    {
        var world = WorldGuard.RequireWorld();
        var laws = world.world_laws;
        if (laws?.dict == null)
            throw new WorldRejection("GAME_REJECTED", "no world loaded");

        return laws;
    }

    /// <summary>Every law asset the game knows, in library order.</summary>
    public static IReadOnlyList<WorldLawAsset> Catalog() => global::AssetManager.world_laws_library.list;

    /// <summary>Known law ids, for a `did_you_mean` list.</summary>
    public static IEnumerable<string> KnownIds()
    {
        foreach (var asset in Catalog())
            yield return asset.id;
    }

    public static WorldLawAsset Asset(string lawId)
    {
        // `has` first: `get` records a miss in the library's own not-found log.
        if (!global::AssetManager.world_laws_library.has(lawId))
            throw LawErrors.UnknownAsset("law", lawId, KnownIds());

        return global::AssetManager.world_laws_library.get(lawId);
    }

    /// <summary>
    /// Stores one law value and runs the window's side effects. Returns the stored value.
    /// A premium law without premium, and an off request for a law that can never be
    /// turned off (the cursed world law), are `GAME_REJECTED` instead of a silent no-op.
    /// </summary>
    public static bool Set(WorldLaws laws, WorldLawAsset asset, bool enabled)
    {
        var option = asset.getOption();
        var plan = LawChange.Plan(option.boolVal, enabled, asset.can_turn_off,
            asset.requires_premium, global::Config.hasPremium);
        if (plan.Refusal == LawRefusal.Premium)
            throw LawErrors.Rejected($"law '{asset.id}' needs the game's premium version");
        if (plan.Refusal == LawRefusal.CannotTurnOff)
            throw LawErrors.Rejected($"law '{asset.id}' can never be turned off");

        option.boolVal = plan.Value;
        if (!plan.Changed)
            return plan.Value;

        if (plan.RunEnabledHook)
            asset.on_state_enabled?.Invoke(option);
        // An unchanged value skips both lines below: `updateCaches` would rebuild the same
        // cache, and `on_switch` (stop wars, mark a cursed world) only runs for a real change.
        laws.updateCaches();
        option.on_switch?.Invoke(option);
        return plan.Value;
    }
}
