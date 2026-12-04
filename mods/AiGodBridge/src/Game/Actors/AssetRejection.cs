using AiGodBridge.Core.Actors;
using WorldBoxBridge.Commands.Action;

namespace AiGodBridge.Game.Actors;

/// <summary>
/// Turns an <see cref="UnknownAsset"/> into the upstream rejection the HTTP layer maps to
/// <c>UNKNOWN_ASSET</c> with a <c>did_you_mean</c> list.
/// </summary>
/// <remarks>
/// Thrown straight from <c>Execute</c>, not through <c>AiGodCommandBase</c>: only upstream's
/// <see cref="BridgeRejectionException"/> carries suggestions, and it is the type the HTTP
/// bridge already understands (GAME_API.md section 1).
/// </remarks>
internal static class AssetRejection
{
    /// <summary>
    /// Throw the rejection for an unknown asset id. <paramref name="kind"/> names the
    /// catalog, for example <c>"unknown trait 'stronk'"</c>.
    /// </summary>
    public static void Throw(UnknownAsset unknown) =>
        throw new BridgeRejectionException("UNKNOWN_ASSET", unknown.Message, unknown.Suggestions);
}
