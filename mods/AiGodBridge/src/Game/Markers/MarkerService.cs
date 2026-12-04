using AiGodBridge.Core.Markers;
using UnityEngine;

namespace AiGodBridge.Game.Markers;

// The one marker store, shared by the commands and the renderer. Both run on the main thread.
internal static class MarkerService
{
    public static readonly MarkerStore Store = new MarkerStore();

    // Set by MarkersStartup. Unity's null check also covers a destroyed component.
    public static MarkerRenderer? Renderer { get; set; }

    // Real time, so markers keep their schedule when the game is paused or sped up.
    public static double Now => Time.realtimeSinceStartupAsDouble;
}
