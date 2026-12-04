using System.Collections.Generic;
using AiGodBridge.Core;
using AiGodBridge.Core.Plots;
using WorldBoxBridge.Commands.Action;

namespace AiGodBridge.Game.Plots;

/// <summary>
/// Rejections the plot commands raise. `UNKNOWN_ASSET` needs the suggestion
/// list, which only `BridgeRejectionException` carries; `ArgError` and
/// `WorldRejection` cannot express it.
/// </summary>
internal static class PlotErrors
{
    /// <summary>`UNKNOWN_ASSET` with the closest known plot type ids.</summary>
    public static BridgeRejectionException UnknownType(string typeId, IEnumerable<string> knownIds) =>
        new("UNKNOWN_ASSET", PlotMessages.UnknownType(typeId), Suggest.Top(typeId, knownIds));
}
