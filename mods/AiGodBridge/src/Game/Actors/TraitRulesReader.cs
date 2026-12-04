using System.Collections.Generic;
using AiGodBridge.Core.Actors;

namespace AiGodBridge.Game.Actors;

/// <summary>
/// Reads one actor trait asset's rules for <see cref="TraitPlan"/>. Main thread only.
/// </summary>
internal static class TraitRulesReader
{
    /// <summary>The rules for one trait id, or null when the game has no such actor trait.</summary>
    public static TraitRules? Lookup(string id)
    {
        var trait = global::AssetManager.traits.get(id);
        return trait == null ? null : From(trait);
    }

    /// <summary>
    /// The rules <c>addTrait(id, pRemoveOpposites: true)</c> applies: the opposites it strips,
    /// the <c>traits_to_remove</c> it always strips, and whether the trait affects the mind.
    /// </summary>
    public static TraitRules From(global::ActorTrait trait)
    {
        var opposites = new List<string>();
        if (trait.opposite_traits != null)
        {
            foreach (var opposite in trait.opposite_traits)
            {
                if (opposite != null && !string.IsNullOrEmpty(opposite.id))
                    opposites.Add(opposite.id!);
            }
        }

        var removes = new List<string>();
        if (trait.traits_to_remove != null)
        {
            foreach (var removed in trait.traits_to_remove)
            {
                if (removed != null && !string.IsNullOrEmpty(removed.id))
                    removes.Add(removed.id!);
            }
        }

        return new TraitRules(opposites, removes, trait.affects_mind);
    }

    /// <summary>True when the actor carries the game's <c>strong_mind</c> tag.</summary>
    public static bool HasStrongMind(global::Actor actor) => actor.hasTag("strong_mind");
}
