using System;
using System.Collections.Generic;
using AiGodBridge.Core.Laws;
using WorldBoxBridge.Commands.Action;

namespace AiGodBridge.Game.Laws;

/// <summary>Rejections the law and age commands raise.</summary>
internal static class LawErrors
{
    /// <summary>
    /// `UNKNOWN_ASSET` with the closest known ids, so a caller can correct a typo.
    /// </summary>
    public static BridgeRejectionException UnknownAsset(
        string kind, string id, IEnumerable<string> knownIds) =>
        new(
            "UNKNOWN_ASSET",
            $"unknown {kind} '{id}'",
            AssetSuggestions.For(id, knownIds));

    /// <summary>`GAME_REJECTED` for a change the game will not make.</summary>
    public static BridgeRejectionException Rejected(string message) => new("GAME_REJECTED", message);

    /// <summary>`BAD_ARGS` for an argument value the game cannot honour.</summary>
    public static BridgeRejectionException BadArgs(string message) => new("BAD_ARGS", message);
}
